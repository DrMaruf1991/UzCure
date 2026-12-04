"""Revision-fenced persistence for imported previews and explicit confirmation."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db_thread import db_in_thread
from app.features.plan_generation.application.media_binding import (
    confirmed_media,
    exercise_at,
    exercise_fingerprint,
    canonical_media_occurrence,
    CANONICAL_MEDIA_IDENTITY,
    managed_media_path,
)
from app.features.plan_generation.domain import GeneratedPlan
from app.features.plan_generation.application.plan_edit_history import record_edit
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.media_ingestion import (
    ImportedMedia,
    MediaImportError,
    MAX_MEDIA_BYTES,
    _verify_container,
)
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.models.plan_media_import import PlanMediaImport


class MediaBindingError(ValueError):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def media_path(job_id: str, asset_id: str) -> str:
    return f"/plans/jobs/{job_id}/media/{asset_id}/content"


def media_url(job_id: str, asset_id: str, api_origin: str | None = None) -> str:
    """Where a client fetches the confirmed bytes.

    `api_origin` is the API host the confirming doctor called (validated by
    media_routes.public_api_origin). The web host serves only static files and
    auth cookies are host-only on the API host, so `APP_BASE_URL + /api` is
    unreachable for every direct consumer (patient pages, published rows); it
    stays only as the fallback for callers without a verified request origin.
    Identity is host-independent either way (`matches_asset`).
    """
    base = api_origin or get_settings().APP_BASE_URL
    return base.rstrip("/") + "/api" + media_path(job_id, asset_id)


def matches_asset(value: str, job_id: str, asset_id: str) -> bool:
    return managed_media_path(value) == "/api" + media_path(job_id, asset_id)


def cleanup_unused_media(db: Session, job: PlanGenerationJob) -> None:
    """Retain current and published bindings; collect only unreferenced assets."""
    paths = {
        managed_media_path(str(exercise.get("video_url") or ""))
        for phase in (job.result_json or {}).get("phases") or []
        for exercise in phase.get("exercises") or []
    }
    published = (
        db.query(PlanExercise.video_url)
        .join(RehabPlan, RehabPlan.id == PlanExercise.plan_id)
        .filter(
            RehabPlan.clinic_id == job.clinic_id,
            RehabPlan.patient_id == job.patient_id,
            RehabPlan.is_approved.is_(True),
            PlanExercise.video_url.isnot(None),
        )
        .all()
    )
    paths.update(managed_media_path(value[0]) for value in published)
    now = datetime.now(timezone.utc)
    for question in (((job.result_json or {}).get("__meta") or {}).get("safety") or {}).get(
        "media_bindings"
    ) or []:
        try:
            if (
                question.get("media_state") == "DOCTOR_MAY_ADD"
                and utc(datetime.fromisoformat(question.get("repreview_expires_at", ""))) > now
            ):
                paths.add(managed_media_path(str(question.get("repreview_url") or "")))
        except (TypeError, ValueError):
            pass  # An invalid/expired candidate is not a live confirmation.
    for asset in db.query(PlanGenerationMedia).filter(PlanGenerationMedia.job_id == job.id).all():
        # On an approved plan a confirmed video awaits (or carries) its recorded
        # media-specific approval; it is never collected as unreferenced.
        if (asset.confirmed_at is None and utc(asset.expires_at) <= now) or (
            asset.confirmed_at is not None and job.status != "approved"
            and "/api" + media_path(job.id, asset.id) not in paths
        ):
            db.delete(asset)
    db.flush()


# A doctor adds a video to a reviewable draft or to an approved plan. On an
# approved plan the confirmed video reaches the patient only through a recorded
# media-specific approval (approve_media_delivery), never by the confirmation.
MEDIA_JOB_STATUSES = ("succeeded", "approved")


def owned_job(
    db: Session,
    *,
    job_id: str,
    doctor_id: int,
    clinic_id: int,
    patient_id: int,
    revision: int,
    lock: bool = False,
) -> PlanGenerationJob:
    query = (
        db.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.id == job_id,
            PlanGenerationJob.doctor_id == doctor_id,
            PlanGenerationJob.clinic_id == clinic_id,
            PlanGenerationJob.patient_id == patient_id,
        )
        .populate_existing()
    )
    job = (query.with_for_update() if lock else query).first()
    if job is None:
        raise MediaBindingError("This patient’s generation was not found.", 404)
    if job.status not in MEDIA_JOB_STATUSES or int(job.edit_count or 0) != revision:
        raise MediaBindingError(
            "The plan changed. Reload it and preview the demonstration on its current version."
        )
    return job


def _original_exercise(result: dict, path: str, current: dict) -> tuple[dict, dict] | None:
    """Recover hidden identity only from exact original clinical content."""
    from app.features.plan_generation.application.pipeline.plan_body import signature_matches
    from app.features.plan_generation.domain.entities import API_WITHHELD_EXERCISE_FIELDS
    artifact = (result.get("__meta") or {}).get("artifact") or {}
    if not signature_matches(artifact, artifact.get("artifact_signature")):
        return None
    original = exercise_at(artifact.get("plan") or {}, path)
    if original is None:
        return None
    def public_fingerprint(exercise):
        return exercise_fingerprint({k: v for k, v in exercise.items() if k not in API_WITHHELD_EXERCISE_FIELDS})
    canonical = canonical_media_occurrence(result, path, current)
    if canonical is None or public_fingerprint(canonical) != public_fingerprint(original):
        return None
    return original, artifact


def shared_video_review_candidates(db: Session, *, exercise_path: str, **scope) -> dict:
    """Read current internal candidates without mutating a draft or importing bytes.

    ROOT V4: candidates are reviewed exercise-media ASSOCIATIONS
    (asset_discovery.shared_video_candidates), never an exact-name match and
    never a raw address. Each names its asset id and an authenticated,
    rights-checked preview path; the response carries no `source_url` (it used
    to return the public /media/exercise-videos/ alias, anonymously servable).
    No automated external video search runs (owner media rule 3).
    """
    from app.models.exercise_library import ExerciseLibrary
    from app.features.plan_generation.application.registry_assets import AssetRequest
    from app.features.plan_generation.infrastructure.asset_discovery import shared_video_candidates

    job = owned_job(db, **scope)
    exercise = exercise_at(job.result_json or {}, exercise_path)
    if exercise is None:
        raise MediaBindingError("This exercise is no longer in the plan.")
    original = _original_exercise(job.result_json or {}, exercise_path, exercise)
    identity = original[0] if original is not None else exercise
    registry_id = str(identity.get("exercise_id") or identity.get("registry_id") or "")
    response = dict(exercise_path=exercise_path, patient_id=scope["patient_id"], master_revision=_master_revision(job.result_json or {}),
                    edit_count=scope["revision"], registry_id=registry_id,
                    state="REGISTRY_UNAVAILABLE", candidates=[])
    row = db.query(ExerciseLibrary).filter(
        *ExerciseLibrary.offerable(), ExerciseLibrary.exercise_id == registry_id,
    ).first()
    if row is None:
        return response
    request = AssetRequest("video", registry_id, row.canonical_name or "")
    candidates = []
    for candidate in shared_video_candidates(db, [request]).get(request.request_id, ()):
        from .catalogue_candidate_admission import association_record, candidate_identity
        record = association_record(db, candidate['source_registry_id'], candidate['source_exercise_version'], candidate['asset_id'])
        if record is None:
            continue
        association, asset = record
        value = {key: candidate[key] for key in (
            "asset_id", "content_sha256", "content_type", "source_registry_id", "source_exercise_version",
            "association", "review_state", "segment", "state", "clinical_review_state",
        )}
        try:
            value['candidate_id'] = candidate_identity(association, asset)
        except (ValueError, TypeError, ArithmeticError):
            continue
        value['association_id'] = association.id
        value['target_match'] = 'doctor_confirmation_required'
        value['preview_endpoint'] = f"/plans/jobs/{job.id}/media/candidates/{value['candidate_id']}/preview"
        candidates.append(value)
    response.update(state="CANDIDATES_AVAILABLE" if candidates else "NOT_FOUND", candidates=candidates)
    return response


def _master_revision(result):
    from app.features.plan_generation.application.presentation_authority import active_contract
    contract = active_contract(result)
    if contract is not None:
        return contract[0].get('revision')
    meta = result.get('__meta') or {}
    if 'clinical_master' in meta or 'clinical_master' in (meta.get('artifact') or {}):
        raise MediaBindingError('The current clinical master is invalid.', 409)
    return None


def _target_fingerprint(result, path, exercise):
    from app.features.plan_generation.application.media_binding import _media_exercise_fingerprint
    fingerprint = _media_exercise_fingerprint(result, path, exercise, canonical_english=True)
    if fingerprint is None:
        raise MediaBindingError('The exercise presentation is not current and verified.', 409)
    return fingerprint


def _matches_target(asset, result, path, exercise):
    if exercise is None:
        return False
    contract = getattr(asset, 'exercise_identity_contract', None)
    if contract == CANONICAL_MEDIA_IDENTITY:
        if asset.confirmed_at is None and asset.preview_master_revision != _master_revision(result):
            return False
        return _target_fingerprint(result, path, exercise) == asset.exercise_fingerprint
    if contract is None:
        # Historical rows retain exactly their original raw identity contract;
        # no opportunistic raw/canonical fallback is allowed for a new row.
        return exercise_fingerprint(exercise) == asset.exercise_fingerprint
    return False


def preview_catalogue_candidate(db, *, candidate_id, exercise_path, expected_master_revision, **scope):
    """Admit an offered exact association through the owning Doctor, never a worker."""
    from .catalogue_candidate_admission import association_record, validate_source
    from .media_permissions import canonical_source, context_for
    from .source_permission_repo import SourcePermissionRepository, PermissionAuthorityError
    try:
        job = owned_job(db, **scope)
        if _master_revision(job.result_json or {}) != expected_master_revision:
            raise MediaBindingError('The clinical master changed. Reload the plan.', 409)
        offered = shared_video_review_candidates(db, exercise_path=exercise_path, **scope)
        selected = next((item for item in offered['candidates'] if item['candidate_id'] == candidate_id), None)
        if selected is None:
            raise MediaBindingError('This demonstration candidate is no longer offered.', 409)
        record = association_record(db, selected['source_registry_id'], selected['source_exercise_version'], selected['asset_id'])
        if record is None:
            raise MediaBindingError('This demonstration association is unavailable.', 409)
        association, asset = record
        row, review = validate_source(db, association, asset)
        exercise = exercise_at(job.result_json or {}, exercise_path)
        fingerprint = _target_fingerprint(job.result_json or {}, exercise_path, exercise)
        identity = SourcePermissionRepository(db).resolve_plan_registered_object(row.exercise_id, context_for(scope, fingerprint))
        source_url, source_hash = canonical_source(row.video_url)
        if (identity.content_sha256 != asset.content_sha256 or identity.source_uri_sha256 != source_hash
                or asset.content_type not in (None, identity.content_type)):
            raise MediaBindingError('The registered object differs from this demonstration association.', 409)
        source = PlanGenerationMedia(clinic_id=scope['clinic_id'], registry_exercise_id=row.exercise_id,
            registry_content_review=review, managed_object_id=identity.object_id, source_url=source_url,
            source_url_sha=source_hash, content_sha256=identity.content_sha256,
            content_size=identity.content_size, content_type=identity.content_type,
            registry_media_association_id=association.id, registry_exercise_version=association.exercise_version,
            registry_media_asset_id=asset.id, registry_media_candidate_id=candidate_id,
            segment_start_seconds=association.segment_start_seconds, segment_end_seconds=association.segment_end_seconds)
        value = _native_preview(db, job=job, source=source, exercise_path=exercise_path,
                                fingerprint=fingerprint, scope=scope)
        db.commit()
        return value
    except PermissionAuthorityError as exc:
        db.rollback()
        raise MediaBindingError('Current permission for this demonstration is unavailable.', 403) from exc
    except BaseException:
        db.rollback()
        raise


def preview_description(asset: PlanGenerationMedia) -> dict:
    """The client's view of a preview: a managed authenticated path, never the source address."""
    from app.features.plan_generation.domain.media_lifecycle import (
        DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL, DOCTOR_URL_PREVIEWABLE,
    )

    attested = getattr(asset, "doctor_attestation", None) or {}
    from .catalogue_candidate_admission import segment_for, candidate_provenance
    return {
        "media_status": DOCTOR_URL_PREVIEWABLE if asset.confirmed_at is None else DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL,
        "submission_id": attested.get("submission_id"),
        "authority": attested.get("authority") or (
            "registry_native" if asset.storage_kind == "native" else "recorded_source_permission"
        ),
        "source_host": attested.get("source_host"),
        "licence_basis": attested.get("licence_basis"),
        "attribution": attested.get("attribution"),
        "asset_id": asset.id,
        "preview_token": asset.preview_token,
        "preview_path": media_path(asset.job_id, asset.id),
        "exercise_path": asset.exercise_path,
        "patient_id": asset.patient_id,
        "edit_count": asset.preview_revision,
        "content_type": asset.content_type,
        "content_size": asset.content_size,
        "expires_at": utc(asset.expires_at).isoformat(),
        "segment": segment_for(asset),
        "registry_candidate": candidate_provenance(asset),
    }


# NATIVE (MANAGED) DEMONSTRATIONS (P3 native gateway, 2026-10-08).
#
# A reviewed registry demonstration reaches a plan as a managed native object
# the worker admitted (infrastructure/native_plan_media.py). Its preview and
# confirmation never copy, decode or re-import bytes: the Doctor previews the
# same immutable object through the managed content route, and confirmation
# re-checks current source rights, the object's exact bytes (outside any
# transaction) and the exact registry review and exercise revision. Only the
# Doctor's explicit confirmation sets confirmed_at/confirmed_revision.
MAX_UNCONFIRMED_PREVIEWS = 5


def native_object_store():
    from app.core.managed_media_storage import MediaStorageError, NativeMediaStore

    settings = get_settings()
    if not settings.NATIVE_MEDIA_SOURCE_ROOT or not settings.NATIVE_MEDIA_OBJECT_ROOT:
        raise MediaBindingError("Private demonstration storage is not configured.", 503)
    try:
        return NativeMediaStore(settings.NATIVE_MEDIA_SOURCE_ROOT, settings.NATIVE_MEDIA_OBJECT_ROOT)
    except MediaStorageError as exc:
        raise MediaBindingError("Private demonstration storage is unavailable.", 503) from exc


def _native_source(db: Session, job: PlanGenerationJob, source_url: str) -> PlanGenerationMedia | None:
    """The managed native asset of THIS job that ``source_url`` names, if any."""
    if managed_media_path(source_url) is None:
        return None
    for asset in db.query(PlanGenerationMedia).filter(
        PlanGenerationMedia.job_id == job.id,
        PlanGenerationMedia.clinic_id == job.clinic_id,
        PlanGenerationMedia.storage_kind == "native",
    ).all():
        if matches_asset(source_url, job.id, asset.id):
            return asset
    return None


def _current_registry_review(db: Session, asset: PlanGenerationMedia) -> dict:
    """The exact recorded clinical review the native asset was admitted with, still current."""
    from app.core.registry_media_authority import registry_media_review
    from app.models.exercise_library import ExerciseLibrary

    row = (
        db.query(ExerciseLibrary)
        .filter(ExerciseLibrary.exercise_id == asset.registry_exercise_id, *ExerciseLibrary.offerable())
        .populate_existing()
        .one_or_none()
    )
    review = registry_media_review(row) if row is not None else None
    if review is None or review != asset.registry_content_review:
        raise MediaBindingError(
            "This demonstration's clinical review changed. It is no longer offered for this exercise.", 409
        )
    from .catalogue_candidate_admission import validate_saved_candidate
    validate_saved_candidate(db, asset)
    return review


def _native_identity(db: Session, asset: PlanGenerationMedia, scope: dict, fingerprint: str):
    """Current immutable object identity, read under the owning Doctor's fence."""
    from .media_permissions import context_for
    from .source_permission_repo import PermissionAuthorityError, SourcePermissionRepository

    try:
        identity = SourcePermissionRepository(db).resolve_plan_native_object(
            asset.managed_object_id, context_for(scope, fingerprint)
        )
    except (PermissionAuthorityError, ValueError) as exc:
        raise MediaBindingError("Current permission for this demonstration is unavailable.", 403) from exc
    if (
        identity.content_sha256 != asset.content_sha256
        or identity.content_size != asset.content_size
        or identity.content_type != asset.content_type
        or identity.source_uri_sha256 != asset.source_url_sha
    ):
        raise MediaBindingError("The saved demonstration no longer matches its stored object.", 409)
    return identity


def _native_preview(
    db: Session, *, job: PlanGenerationJob, source: PlanGenerationMedia, exercise_path: str,
    fingerprint: str, scope: dict,
) -> dict:
    """A managed preview of ``source``'s object for this exact revision and exercise."""
    from app.features.plan_generation.domain.source_permissions import PermissionRequest

    from .media_permissions import CONTENT, authorize_asset, context_for, media_operation
    from .source_permission_repo import (
        PermissionAuthorityError,
        PermissionRevisionConflict,
        SourcePermissionRepository,
    )

    master_revision = _master_revision(job.result_json or {})
    review = _current_registry_review(db, source)
    now = datetime.now(timezone.utc)
    current = (
        db.query(PlanGenerationMedia)
        .filter(
            PlanGenerationMedia.job_id == job.id,
            PlanGenerationMedia.doctor_id == scope["doctor_id"],
            PlanGenerationMedia.clinic_id == scope["clinic_id"],
            PlanGenerationMedia.preview_revision == scope["revision"],
            PlanGenerationMedia.exercise_path == exercise_path,
            PlanGenerationMedia.exercise_fingerprint == fingerprint,
            PlanGenerationMedia.storage_kind == "native",
            PlanGenerationMedia.managed_object_id == source.managed_object_id,
            PlanGenerationMedia.exercise_identity_contract == CANONICAL_MEDIA_IDENTITY,
            PlanGenerationMedia.preview_master_revision == _master_revision(job.result_json or {}),
            PlanGenerationMedia.registry_media_candidate_id == source.registry_media_candidate_id,
            PlanGenerationMedia.confirmed_at.is_(None),
            PlanGenerationMedia.expires_at > now,
        )
        .first()
    )
    if current is not None:
        # The worker's admitted asset (or an earlier preview) for exactly this
        # revision and exercise content: current rights, same object.
        authorize_asset(db, asset=current, scope=scope)
        _native_identity(db, current, scope, fingerprint)
        _current_registry_review(db, current)
        return preview_description(current)
    # A stale revision, an edited exercise, an expired preview or a confirmed
    # asset being re-previewed: a new preview of the same immutable object,
    # admitted now under the owning Doctor and current rights. No bytes move.
    identity = _native_identity(db, source, scope, fingerprint)
    if identity.content_sha256 != review.get("content_sha256"):
        raise MediaBindingError("The demonstration's bytes differ from its clinical review.", 409)
    repo = SourcePermissionRepository(db)
    context = context_for(scope, fingerprint)
    asset_id = str(uuid.uuid4())
    try:
        resource = repo.resolve_media_resource(
            identity.resource_id, context, source_uri_sha256=identity.source_uri_sha256
        )
        if resource.resource_version != identity.resource_version or resource.content_sha256 not in (
            None, identity.content_sha256,
        ):
            raise PermissionAuthorityError("Native object and permission resource differ")
        request = PermissionRequest(
            **resource.model_dump(exclude={"context", "content_sha256"}), context=context,
            content_sha256=identity.content_sha256, actions=CONTENT,
            use_scope="case" if context.patient_id is None else "plan",
        )
        decision = repo.evaluate_media_use(request)
        repo.record_usage(request, operation_key=media_operation(asset_id))
    except (PermissionAuthorityError, PermissionRevisionConflict, ValueError) as exc:
        raise MediaBindingError("Current permission for this demonstration is unavailable.", 403) from exc
    locked = owned_job(db, **scope, lock=True)
    if _master_revision(locked.result_json or {}) != master_revision:
        raise MediaBindingError('The clinical master changed. Reload the plan.', 409)
    exercise = exercise_at(locked.result_json or {}, exercise_path)
    if exercise is None or _target_fingerprint(locked.result_json or {}, exercise_path, exercise) != fingerprint:
        raise MediaBindingError("The exercise changed. Preview the demonstration on the current plan.")
    _current_registry_review(db, source)
    from .catalogue_candidate_admission import validate_saved_candidate
    validate_saved_candidate(db, source, lock=True)
    live = db.query(PlanGenerationMedia).filter(
        PlanGenerationMedia.job_id == job.id,
        PlanGenerationMedia.confirmed_at.is_(None),
        PlanGenerationMedia.expires_at > now,
    ).count()
    if live >= MAX_UNCONFIRMED_PREVIEWS:
        raise MediaBindingError("The demonstration preview limit for this plan has been reached.", 429)
    expires = now + timedelta(hours=1)
    if decision.recheck_at is not None:
        expires = min(expires, utc(decision.recheck_at))
    from .catalogue_candidate_admission import copy_candidate_identity
    asset = PlanGenerationMedia(
        id=asset_id, job_id=job.id, doctor_id=scope["doctor_id"], clinic_id=scope["clinic_id"],
        patient_id=scope["patient_id"], exercise_path=exercise_path, exercise_fingerprint=fingerprint,
        preview_revision=scope["revision"], source_url=source.source_url, source_url_sha=source.source_url_sha,
        preview_token=secrets.token_urlsafe(32), content_type=identity.content_type,
        content_sha256=identity.content_sha256, content_size=identity.content_size, content_base64=None,
        storage_kind="native", managed_object_id=source.managed_object_id,
        registry_exercise_id=source.registry_exercise_id, registry_content_review=dict(review),
        exercise_identity_contract=CANONICAL_MEDIA_IDENTITY,
        preview_master_revision=_master_revision(locked.result_json or {}),
        **copy_candidate_identity(source),
        created_at=now, expires_at=expires,
    )
    db.add(asset)
    db.flush()
    return preview_description(asset)


def verify_native_bytes(db: Session, *, asset_id: str, preview_token: str, **scope):
    """Verify every chunk of the object a native confirmation names, outside any transaction.

    Returns the verified descriptor (None for an inline asset). The caller
    re-reads the identity under its locks and requires the same descriptor.
    """
    candidate = db.query(PlanGenerationMedia).filter_by(
        id=asset_id, job_id=scope["job_id"], doctor_id=scope["doctor_id"],
        clinic_id=scope["clinic_id"], patient_id=scope["patient_id"],
    ).first()
    if candidate is None or not secrets.compare_digest(candidate.preview_token, preview_token):
        db.rollback()
        raise MediaBindingError("The demonstration preview was not found.", 404)
    if candidate.storage_kind != "native":
        db.rollback()
        return None
    current = db.query(PlanGenerationJob.edit_count).filter_by(id=scope["job_id"]).scalar()
    identity = _native_identity(
        db, candidate, {**scope, "revision": int(current or 0)}, candidate.exercise_fingerprint
    )
    # End the transaction before reading the object: no locks across file IO.
    db.commit()
    from app.core.managed_media_storage import MediaStorageError

    store = native_object_store()
    try:
        for _ in store.iter_verified(identity.descriptor, start=0, end=identity.descriptor.content_size - 1):
            pass
    except (MediaStorageError, OSError, ValueError) as exc:
        raise MediaBindingError("The stored demonstration could not be verified. Preview it again.", 409) from exc
    return identity.descriptor


def prepare_preview(
    db: Session, *, source_url: str, exercise_path: str, resource_selector=None,
    submission_id: str | None = None, **scope
) -> tuple[dict | None, str, ImportedMedia | None]:
    """Admit a preview of `source_url` for one exercise of this plan revision.

    `submission_id` names the doctor's Add Video attempt (doctor_media_url): an
    address it admitted on the doctor's attestation needs no recorded source
    rights; every other address still needs them (authorize_source).
    """
    from .doctor_media_url import DOCTOR_ATTESTATION, submission_for
    from .media_permissions import authorize_asset, authorize_source

    job = owned_job(db, **scope)
    exercise = exercise_at(job.result_json or {}, exercise_path)
    if exercise is None:
        raise MediaBindingError("This exercise is no longer in the plan.")
    fingerprint = _target_fingerprint(job.result_json or {}, exercise_path, exercise)
    native = _native_source(db, job, source_url)
    if native is not None:
        return _native_preview(db, job=job, source=native, exercise_path=exercise_path,
                               fingerprint=fingerprint, scope=scope), fingerprint, None
    source_hash = hashlib.sha256(source_url.encode()).hexdigest()
    existing = (
        db.query(PlanGenerationMedia)
        .filter(
            PlanGenerationMedia.job_id == job.id,
            PlanGenerationMedia.doctor_id == scope["doctor_id"],
            PlanGenerationMedia.clinic_id == scope["clinic_id"],
            PlanGenerationMedia.preview_revision == scope["revision"],
            PlanGenerationMedia.exercise_path == exercise_path,
            PlanGenerationMedia.exercise_fingerprint == fingerprint,
            PlanGenerationMedia.source_url_sha == source_hash,
            PlanGenerationMedia.exercise_identity_contract == CANONICAL_MEDIA_IDENTITY,
            PlanGenerationMedia.preview_master_revision == _master_revision(job.result_json or {}),
            PlanGenerationMedia.confirmed_at.is_(None),
            PlanGenerationMedia.expires_at > datetime.now(timezone.utc),
        )
        .first()
    )
    if existing:
        authorize_asset(db, asset=existing, scope=scope)
        return preview_description(existing), fingerprint, None
    # Re-previewing our own durable asset uses the stored bytes, never a
    # credential-bearing HTTP request to ourselves.
    for asset in (
        db.query(PlanGenerationMedia)
        .filter(
            PlanGenerationMedia.job_id == job.id,
            PlanGenerationMedia.doctor_id == scope["doctor_id"],
            PlanGenerationMedia.clinic_id == scope["clinic_id"],
            PlanGenerationMedia.confirmed_at.isnot(None),
        )
        .all()
    ):
        if matches_asset(source_url, job.id, asset.id):
            authorize_asset(db, asset=asset, scope=scope, fingerprint=fingerprint)
            content = base64.b64decode(asset.content_base64, validate=True)
            authorize_asset(db, asset=asset, scope=scope, fingerprint=fingerprint, content=content)
            return (
                None,
                fingerprint,
                ImportedMedia(
                    content, asset.content_type
                ),
            )
    submission = submission_for(db, submission_id, **scope)
    if submission is not None and submission.authority == DOCTOR_ATTESTATION:
        if submission.exercise_path != exercise_path or submission.exercise_fingerprint != fingerprint:
            raise MediaBindingError("The exercise changed. Add the video again on the current plan.")
        return None, fingerprint, None
    authorize_source(db, source_url=source_url, fingerprint=fingerprint, scope=scope,
                     resource_selector=resource_selector)
    return None, fingerprint, None


def persist_preview(
    db: Session,
    *,
    source_url: str,
    exercise_path: str,
    fingerprint: str,
    imported: ImportedMedia,
    lease_id: str | None = None,
    resource_selector=None,
    submission_id: str | None = None,
    **scope,
) -> dict:
    from app.features.plan_generation.domain.media_lifecycle import DOCTOR_URL_PREVIEWABLE

    from .doctor_media_url import DOCTOR_ATTESTATION, asset_attestation, submission_for, transition
    from .media_permissions import authorize_asset, authorize_source

    # Permission order is patient -> dataset -> job. Do not take a job row
    # lock before the authority barrier, including post-fetch and cache paths.
    existing, _, _ = prepare_preview(
        db, source_url=source_url, exercise_path=exercise_path,
        resource_selector=resource_selector, submission_id=submission_id, **scope
    )
    if existing:
        db.commit()
        return existing
    asset_id = str(uuid.uuid4())
    submission = submission_for(db, submission_id, **scope)
    attestation = None
    previous = next((row for row in db.query(PlanGenerationMedia).filter_by(
        job_id=scope["job_id"], doctor_id=scope["doctor_id"], clinic_id=scope["clinic_id"],
    ).all() if matches_asset(source_url, scope["job_id"], row.id)), None)
    if previous is not None:
        source_url, _ = authorize_asset(
            db, asset=previous, scope=scope, fingerprint=fingerprint,
            content=imported.content, new_asset_id=asset_id,
        )
        attestation = copy.deepcopy(previous.doctor_attestation) if previous.doctor_attestation else None
    elif submission is not None and submission.authority == DOCTOR_ATTESTATION:
        # The doctor's recorded attestation is this address's authority; the
        # bytes passed every automatic check in the importer.
        source_url = submission.source_url
        attestation = asset_attestation(
            submission, content_sha256=hashlib.sha256(imported.content).hexdigest()
        )
    else:
        source_url, _ = authorize_source(
            db, source_url=source_url, fingerprint=fingerprint, scope=scope,
            resource_selector=resource_selector, content=imported.content, asset_id=asset_id,
        )
    job = owned_job(db, **scope, lock=True)
    if (
        lease_id is not None
        and db.query(PlanMediaImport.id)
        .filter(
            PlanMediaImport.id == lease_id,
            PlanMediaImport.job_id == job.id,
            PlanMediaImport.doctor_id == scope["doctor_id"],
            PlanMediaImport.clinic_id == scope["clinic_id"],
            PlanMediaImport.expires_at > datetime.now(timezone.utc),
        )
        .first()
        is None
    ):
        raise MediaBindingError("This import expired. Preview the demonstration again.", 410)
    cleanup_unused_media(db, job)
    exercise = exercise_at(job.result_json or {}, exercise_path)
    if exercise is None or _target_fingerprint(job.result_json or {}, exercise_path, exercise) != fingerprint:
        raise MediaBindingError(
            "The exercise changed during import. Preview it again on the current plan."
        )
    if len(imported.content) > MAX_MEDIA_BYTES:
        raise MediaBindingError("Choose a demonstration no larger than 20 MiB.", 422)
    _verify_container(imported.content, imported.content_type)
    assets = db.query(PlanGenerationMedia).filter(PlanGenerationMedia.job_id == job.id).all()
    live = []
    for previous in assets:
        if previous.confirmed_at is None and utc(previous.expires_at) <= datetime.now(timezone.utc):
            db.delete(previous)
        else:
            live.append(previous)
    if (
        sum(asset.confirmed_at is None for asset in live) >= 5
        or sum(asset.content_size for asset in live) + len(imported.content) > 200 * 1024 * 1024
    ):
        raise MediaBindingError(
            "The demonstration storage limit for this plan has been reached.", 429
        )
    asset = PlanGenerationMedia(
        id=asset_id,
        job_id=job.id,
        doctor_id=scope["doctor_id"],
        clinic_id=scope["clinic_id"],
        patient_id=scope["patient_id"],
        exercise_path=exercise_path,
        exercise_fingerprint=fingerprint,
        preview_revision=scope["revision"],
        source_url=source_url,
        source_url_sha=hashlib.sha256(source_url.encode()).hexdigest(),
        preview_token=secrets.token_urlsafe(32),
        content_type=imported.content_type,
        content_size=len(imported.content),
        content_sha256=hashlib.sha256(imported.content).hexdigest(),
        content_base64=base64.b64encode(imported.content).decode("ascii"),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        # The Add Video attempt this asset answers; on recorded source rights
        # it names the attempt only (authority stays the recorded rights).
        doctor_attestation=attestation if attestation is not None or submission is None else {
            "authority": submission.authority, "submission_id": submission.id,
            "source_host": submission.source_host,
        },
        exercise_identity_contract=CANONICAL_MEDIA_IDENTITY,
        preview_master_revision=_master_revision(job.result_json or {}),
    )
    db.add(asset)
    if submission is not None:
        transition(submission, DOCTOR_URL_PREVIEWABLE, actor=int(scope["doctor_id"]),
                   asset_id=asset.id, content_sha256=asset.content_sha256)
    db.commit()
    return preview_description(asset)


def record_inspection(
    db: Session,
    *,
    asset_id: str,
    preview_token: str,
    exercise_path: str,
    **scope,
) -> dict:
    """Record the owning Doctor's explicit inspection of one exact preview.

    The only writer of `previewed_at`. A byte read is not a Doctor action: a
    media element opens with `Range: bytes=0-`, browsers preload, and any page
    can embed a source, so no GET, HEAD or Range read records inspection. The
    record binds the preview token, owner, clinic, patient, exercise and plan
    revision exactly as confirmation does, and re-measures current source
    permission and stored bytes before writing. Idempotent.
    """
    from .media_permissions import authorize_asset

    try:
        # Lock in the same job -> asset order as confirmation and activation.
        job = (
            db.query(PlanGenerationJob)
            .filter(
                PlanGenerationJob.id == scope["job_id"],
                PlanGenerationJob.doctor_id == scope["doctor_id"],
                PlanGenerationJob.clinic_id == scope["clinic_id"],
                PlanGenerationJob.patient_id == scope["patient_id"],
            )
            .populate_existing()
            .with_for_update()
            .first()
        )
        asset = None if job is None else (
            db.query(PlanGenerationMedia)
            .filter(
                PlanGenerationMedia.id == asset_id,
                PlanGenerationMedia.job_id == job.id,
                PlanGenerationMedia.doctor_id == scope["doctor_id"],
                PlanGenerationMedia.clinic_id == scope["clinic_id"],
                PlanGenerationMedia.patient_id == scope["patient_id"],
            )
            .populate_existing()
            .with_for_update()
            .first()
        )
        if asset is None or not asset.preview_token or not secrets.compare_digest(
            asset.preview_token, preview_token
        ):
            raise MediaBindingError("The demonstration preview was not found.", 404)
        if asset.confirmed_at is not None:
            raise MediaBindingError("This demonstration is already confirmed on the plan.")
        if asset.preview_revision != scope["revision"] or asset.exercise_path != exercise_path:
            raise MediaBindingError("This preview belongs to a different exercise or plan version.")
        if job.status not in MEDIA_JOB_STATUSES or int(job.edit_count or 0) != scope["revision"]:
            raise MediaBindingError("The plan changed. Reload and preview again.")
        if utc(asset.expires_at) <= datetime.now(timezone.utc):
            raise MediaBindingError("This preview expired. Preview the demonstration again.", 410)
        exercise = exercise_at(job.result_json or {}, exercise_path)
        if not _matches_target(asset, job.result_json or {}, exercise_path, exercise):
            raise MediaBindingError("The exercise changed. Preview the demonstration again.")
        permission_scope = {**scope, "revision": int(job.edit_count or 0)}
        if asset.storage_kind == "native":
            authorize_asset(db, asset=asset, scope=permission_scope)
            _current_registry_review(db, asset)
            _native_identity(db, asset, permission_scope, asset.exercise_fingerprint)
        else:
            content = base64.b64decode(asset.content_base64 or "", validate=True)
            if (
                len(content) != asset.content_size
                or hashlib.sha256(content).hexdigest() != asset.content_sha256
            ):
                raise MediaBindingError("The saved demonstration could not be verified.", 403)
            authorize_asset(db, asset=asset, scope=permission_scope, content=content)
        if asset.previewed_at is None:
            asset.previewed_at = datetime.now(timezone.utc)
        previewed_at = utc(asset.previewed_at).isoformat()
        db.commit()
        return {
            "job_id": scope["job_id"],
            "asset_id": asset.id,
            "exercise_path": exercise_path,
            "edit_count": scope["revision"],
            "previewed_at": previewed_at,
        }
    except BaseException:
        db.rollback()
        raise


async def confirm_preview(
    db: Session,
    *,
    asset_id: str,
    preview_token: str,
    exercise_path: str,
    api_origin: str | None = None,
    **scope,
) -> dict:
    verified = None

    def read_locked():
        from .media_permissions import authorize_asset

        candidate = db.query(PlanGenerationMedia).filter_by(
            id=asset_id, job_id=scope["job_id"], doctor_id=scope["doctor_id"],
            clinic_id=scope["clinic_id"], patient_id=scope["patient_id"],
        ).first()
        current = db.query(PlanGenerationJob.edit_count).filter_by(
            id=scope["job_id"], doctor_id=scope["doctor_id"], clinic_id=scope["clinic_id"],
            patient_id=scope["patient_id"],
        ).first()
        if candidate is None or current is None or not secrets.compare_digest(
            candidate.preview_token, preview_token
        ):
            raise MediaBindingError("The demonstration preview was not found.", 404)
        authorize_asset(db, asset=candidate, scope={**scope, "revision": current.edit_count})
        if candidate.storage_kind == "native":
            # No inline bytes exist: the object was verified chunk by chunk
            # outside any transaction (verify_native_bytes); its identity must
            # be the same now, under these locks, with the same recorded review.
            identity = _native_identity(db, candidate, {**scope, "revision": current.edit_count},
                                        candidate.exercise_fingerprint)
            if verified is None or identity.descriptor != verified:
                raise MediaBindingError("The stored demonstration changed. Preview it again.", 409)
            _current_registry_review(db, candidate)
        else:
            content = base64.b64decode(candidate.content_base64, validate=True)
            authorize_asset(db, asset=candidate, scope={**scope, "revision": current.edit_count},
                            content=content)
        # Lock in the same job→asset order as ordinary saves and activation.
        job = (
            db.query(PlanGenerationJob)
            .filter(
                PlanGenerationJob.id == scope["job_id"],
                PlanGenerationJob.doctor_id == scope["doctor_id"],
                PlanGenerationJob.clinic_id == scope["clinic_id"],
                PlanGenerationJob.patient_id == scope["patient_id"],
            )
            .populate_existing()
            .with_for_update()
            .first()
        )
        if job is None:
            raise MediaBindingError("This patient’s generation was not found.", 404)
        asset = (
            db.query(PlanGenerationMedia)
            .filter(
                PlanGenerationMedia.id == asset_id,
                PlanGenerationMedia.job_id == job.id,
                PlanGenerationMedia.doctor_id == scope["doctor_id"],
                PlanGenerationMedia.clinic_id == scope["clinic_id"],
                PlanGenerationMedia.patient_id == scope["patient_id"],
            )
            .with_for_update()
            .first()
        )
        if asset is None or not secrets.compare_digest(asset.preview_token, preview_token):
            raise MediaBindingError("The demonstration preview was not found.", 404)
        if asset.preview_revision != scope["revision"] or asset.exercise_path != exercise_path:
            raise MediaBindingError("This preview belongs to a different exercise or plan version.")
        exercise = exercise_at(job.result_json or {}, exercise_path)
        approved = job.status == "approved"
        if asset.confirmed_at is not None:
            if approved and asset.confirmed_revision == int(job.edit_count or 0):
                # Confirmed on the approved plan: awaiting (or carrying) its
                # recorded media-specific approval. A replay changes nothing.
                return asset, None, media_url(job.id, asset.id, api_origin), int(job.edit_count or 0), True
            if (
                exercise is None
                or not confirmed_media(job.result_json, exercise_path, exercise)
                or not matches_asset(str(exercise.get("video_url") or ""), job.id, asset.id)
            ):
                raise MediaBindingError("This confirmation no longer matches the current plan.")
            return asset, None, exercise["video_url"], int(job.edit_count or 0), False
        if job.status not in MEDIA_JOB_STATUSES or int(job.edit_count or 0) != scope["revision"]:
            raise MediaBindingError("The plan changed. Reload and preview again.")
        if utc(asset.expires_at) <= datetime.now(timezone.utc):
            raise MediaBindingError("This preview expired. Preview the demonstration again.", 410)
        if asset.previewed_at is None:
            raise MediaBindingError("Open the demonstration preview before confirming it.")
        if approved:
            # OWNER RULE 6: a video confirmed after the plan was approved never
            # changes the approved plan and never reaches the patient by this
            # confirmation; it waits for the recorded media-specific approval
            # (approve_media_delivery).
            if not _matches_target(asset, job.result_json or {}, exercise_path, exercise):
                raise MediaBindingError("The exercise changed. Preview the demonstration again.")
            return asset, None, media_url(job.id, asset.id, api_origin), int(job.edit_count or 0), True
        result = copy.deepcopy(job.result_json or {})
        exercise = exercise_at(result, exercise_path)
        if not _matches_target(asset, result, exercise_path, exercise):
            raise MediaBindingError("The exercise changed. Preview the demonstration again.")
        url = media_url(job.id, asset.id, api_origin)
        # media_state is part of the delivered exercise contract
        # (entities.Exercise: available / not_required / unavailable); a bound
        # demonstration is "available", never "unavailable" beside has_video.
        exercise.update(
            video_url=url,
            has_video=True,
            video_source="doctor_confirmed",
            media_asset_id=asset.id,
            media_state="available",
        )
        # WHICH EXERCISE, WHO, AND WHAT WAS CHECKED — in the plan's own
        # record, not only in the media row: the registry exercise the
        # demonstration belongs to, the confirming doctor, and the validation
        # it passed. Plan-scoped: nothing here touches the global registry.
        match = re.fullmatch(r"phases\.(\d+)\.exercises\.(\d+)", exercise_path)
        phase_number = None
        if match:
            try:
                phase_number = int(result["phases"][int(match[1])].get("phase_number") or int(match[1]) + 1)
            except (KeyError, IndexError, TypeError, ValueError):
                phase_number = None
        exercise_id = next(
            (
                str(row.get("exercise_id") or "") or None
                for row in (result.get("__meta") or {}).get("exercise_provenance") or []
                if isinstance(row, dict)
                and match
                and phase_number is not None
                and int(row.get("phase_number") or 0) == phase_number
                and int(row.get("index") if row.get("index") is not None else -1) == int(match[2])
            ),
            None,
        )
        result.setdefault("__meta", {}).setdefault("confirmed_media", {})[exercise_path] = {
            "asset_id": asset.id,
            "url": url,
            "exercise_id": exercise_id,
            "exercise_fingerprint": asset.exercise_fingerprint,
            "content_sha256": asset.content_sha256,
            "content_type": asset.content_type,
            "source_url_sha": asset.source_url_sha,
            "doctor_id": scope["doctor_id"],
            "previewed_at": utc(asset.previewed_at).isoformat() if asset.previewed_at else None,
            "confirmed_revision": scope["revision"] + 1,
            "confirmed_at": datetime.now(timezone.utc).isoformat(),
            "association": "doctor_confirmed_preview",
            "exercise_identity_contract": asset.exercise_identity_contract,
        }
        attested = asset.doctor_attestation or {}
        if attested.get("authority") == "doctor_attestation":
            # Bound to this exercise and plan version with its source host,
            # attribution, licence status and the checks it passed; the
            # address itself stays in the encrypted media row.
            result["__meta"]["confirmed_media"][exercise_path].update(
                association="doctor_attested_url",
                submission_id=attested.get("submission_id"),
                source_host=attested.get("source_host"),
                licence_basis=attested.get("licence_basis"),
                licence_reference=attested.get("licence_reference"),
                attribution=attested.get("attribution"),
                licence_status=attested.get("licence_status"),
                attested_by=attested.get("attested_by"),
                automatic_checks=list(attested.get("automatic_checks") or []),
            )
        if asset.storage_kind == "native":
            from app.features.plan_generation.application.pipeline.registry_binding import (
                registry_review_digest,
            )

            # Provenance of the confirmed managed object; never its source address.
            result["__meta"]["confirmed_media"][exercise_path].update(
                association="doctor_confirmed_registry_native",
                registry_exercise_id=asset.registry_exercise_id,
                managed_object_id=asset.managed_object_id,
                registry_review_digest=registry_review_digest(asset.registry_content_review),
            )
            from .catalogue_candidate_admission import segment_for, candidate_provenance
            result['__meta']['confirmed_media'][exercise_path].update(
                segment=segment_for(asset), registry_candidate=candidate_provenance(asset))
        for question in ((result.get("__meta") or {}).get("safety") or {}).get(
            "media_bindings"
        ) or []:
            if question.get("claim_path") == exercise_path:
                question.pop("repreview_url", None)
                question.pop("repreview_expires_at", None)
                if asset.storage_kind == "native":
                    # One managed identity everywhere: the ledger names the
                    # asset the Doctor confirmed (a re-preview may have
                    # replaced the worker's original preview row).
                    question.update(preview_candidate_url="/api" + media_path(job.id, asset.id),
                                    media_asset_id=asset.id, managed_object_id=asset.managed_object_id)
        from app.features.plan_generation.application.presentation_authority import (
            active_contract, refresh_master_after_edit,
        )
        # A confirmation writes no prose, so it names no language (the web
        # sends none). It revises an existing master; a FIRST master is made
        # only from prose whose language the doctor named, at the first prose
        # edit - never here, where it would be refused and block the video.
        if active_contract(job.result_json or {}) is not None:
            from app.features.plan_generation.application.presentation_authority import master_body
            canonical_edit = master_body(job.result_json or {})
            canonical_edit['__meta'] = result['__meta']
            canonical_exercise = exercise_at(canonical_edit, exercise_path)
            if canonical_exercise is None:
                raise MediaBindingError('The canonical exercise is unavailable.', 409)
            for field in ('video_url', 'has_video', 'video_source', 'media_asset_id', 'media_state'):
                canonical_exercise[field] = exercise[field]
            refresh_master_after_edit(job.result_json or {}, canonical_edit)
        # Persist the domain's exact public occurrence, just like the worker.
        # Asset/source authority belongs in confirmed_media, not undeclared
        # exercise keys discarded by the public serializer.
        from app.features.plan_generation.domain.entities import Exercise, public_exercise_projection
        public = public_exercise_projection(Exercise.model_validate(exercise).model_dump(mode='json'))
        exercise.clear()
        exercise.update(public)
        record_edit(job.result_json or {}, result, revision=scope["revision"] + 1,
                    doctor_id=scope["doctor_id"], doctor_name=None)
        GeneratedPlan.model_validate(result)
        return asset, result, url, None, False

    try:
        verified = await db_in_thread(
            lambda: verify_native_bytes(db, asset_id=asset_id, preview_token=preview_token, **scope)
        )
        asset, result, url, revision, after_approval = await db_in_thread(read_locked)
        replayed = result is None and (not after_approval or asset.confirmed_at is not None)
        if result is not None:
            revision = await SqlJobRepo(db, commit_on_write=False).update_result(
                job_id=scope["job_id"],
                doctor_id=scope["doctor_id"],
                clinic_id=scope["clinic_id"],
                result=result,
                expected_edit_count=scope["revision"],
            )
        if revision < 0:
            raise MediaBindingError(
                "The plan changed before confirmation. Reload and preview again."
            )

        def finish():
            from app.features.plan_generation.domain.media_lifecycle import (
                DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL,
            )

            from .doctor_media_url import submission_of_asset, transition
            from .media_permissions import authorize_asset

            authorize_asset(
                db, asset=asset, scope={**scope, "revision": revision},
                confirmation_revision=revision,
            )
            if asset.storage_kind == 'native':
                _current_registry_review(db, asset)
            if not replayed:
                asset.confirmed_revision = revision
                asset.confirmed_at = datetime.now(timezone.utc)
                submission = submission_of_asset(db, asset)
                if submission is not None:
                    from .doctor_media_url import assert_same_occurrence

                    current = db.get(PlanGenerationJob, scope["job_id"])
                    assert_same_occurrence(submission, (current.result_json if current else None) or {},
                                           asset.exercise_path)
                    transition(submission, DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL,
                               actor=int(scope["doctor_id"]))
                    if after_approval:
                        submission.events = [*submission.events, {
                            "at": datetime.now(timezone.utc).isoformat(), "actor": int(scope["doctor_id"]),
                            "status": DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL,
                            "media_approval_required": True,
                        }]
            db.commit()

        await db_in_thread(finish)
        from app.features.plan_generation.domain.media_lifecycle import DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL

        return {
            "job_id": scope["job_id"],
            "patient_id": scope["patient_id"],
            "edit_count": revision,
            "asset_id": asset.id,
            "exercise_path": exercise_path,
            "video_url": url,
            "status": "confirmed",
            # The video reaches the patient with the plan approval; on an
            # already approved plan only with the recorded media approval.
            "media_status": DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL,
            "media_approval_required": bool(after_approval),
            "replayed": replayed,
        }
    except BaseException:
        await db_in_thread(db.rollback)
        raise


def approve_media_delivery(
    db: Session, *, asset_id: str, exercise_path: str, api_origin: str | None = None, **scope
) -> dict:
    """The recorded media-specific approval of a video confirmed after plan approval (owner rule 6).

    The approved plan itself is never rewritten. This is the owning Doctor's
    explicit, audited decision to release ONE confirmed video for ONE exercise
    of the approved plan: it re-proves the asset's authority and bytes, binds
    it to the exact published exercise (plan, phase, position) whose content
    is unchanged, and records the decision in audit_logs and on the Add Video
    attempt. Only then does the patient's authenticated content route serve it.
    """
    from app.features.plan_generation.domain.media_lifecycle import DELIVERED
    from app.models.audit_log import AuditLog

    from .doctor_media_url import submission_of_asset, transition
    from .media_permissions import authorize_asset
    from .plan_writer import _coerce_int

    try:
        job = (
            db.query(PlanGenerationJob)
            .filter(
                PlanGenerationJob.id == scope["job_id"],
                PlanGenerationJob.doctor_id == scope["doctor_id"],
                PlanGenerationJob.clinic_id == scope["clinic_id"],
                PlanGenerationJob.patient_id == scope["patient_id"],
            )
            .populate_existing()
            .with_for_update()
            .first()
        )
        if job is None:
            raise MediaBindingError("This patient’s generation was not found.", 404)
        if job.status != "approved" or job.plan_id is None:
            raise MediaBindingError(
                "Only a video added after the plan was approved needs a separate media approval; "
                "it is released with the plan approval otherwise."
            )
        if int(job.edit_count or 0) != scope["revision"]:
            raise MediaBindingError("The plan changed. Reload and try again.")
        asset = (
            db.query(PlanGenerationMedia)
            .filter(
                PlanGenerationMedia.id == asset_id,
                PlanGenerationMedia.job_id == job.id,
                PlanGenerationMedia.doctor_id == scope["doctor_id"],
                PlanGenerationMedia.clinic_id == scope["clinic_id"],
                PlanGenerationMedia.patient_id == scope["patient_id"],
            )
            .with_for_update()
            .first()
        )
        if asset is None or asset.exercise_path != exercise_path:
            raise MediaBindingError("The demonstration was not found for this exercise.", 404)
        if asset.confirmed_at is None or asset.confirmed_revision != int(job.edit_count or 0):
            raise MediaBindingError("Confirm the previewed video for this exercise before approving its delivery.")
        exercise = exercise_at(job.result_json or {}, exercise_path)
        if not _matches_target(asset, job.result_json or {}, exercise_path, exercise):
            raise MediaBindingError("The exercise changed. Preview the demonstration again.")
        if asset.storage_kind == "native":
            authorize_asset(db, asset=asset, scope=scope)
            _native_identity(db, asset, scope, asset.exercise_fingerprint)
            _current_registry_review(db, asset)
            from .catalogue_candidate_admission import validate_saved_candidate
            validate_saved_candidate(db, asset, lock=True)
        else:
            content = base64.b64decode(asset.content_base64 or "", validate=True)
            authorize_asset(db, asset=asset, scope=scope, content=content)
        match = re.fullmatch(r"phases\.(\d+)\.exercises\.(\d+)", exercise_path)
        phases = (job.result_json or {}).get("phases") or []
        phase_number = _coerce_int(phases[int(match[1])].get("phase_number"), default=1) or 1
        row = (
            db.query(PlanExercise)
            .filter(
                PlanExercise.plan_id == job.plan_id,
                PlanExercise.clinic_id == scope["clinic_id"],
                PlanExercise.phase_number == phase_number,
                PlanExercise.sort_order == phase_number * 100 + int(match[2]),
            )
            .with_for_update()
            .first()
        )
        if row is None:
            raise MediaBindingError("The approved exercise was not found in the published plan.", 409)
        url = media_url(job.id, asset.id, api_origin)
        replayed = matches_asset(str(row.video_url or ""), job.id, asset.id)
        if not replayed:
            row.video_url = url
            row.video_source = "doctor_added"
            attested = asset.doctor_attestation or {}
            db.add(AuditLog(
                event_type="plan.media.approve_delivery_after_plan_approval",
                actor_id=scope["doctor_id"], actor_role="doctor", resource_type="plan_exercise",
                resource_id=str(row.id), action="approve_media_delivery",
                detail=json.dumps({
                    "job_id": job.id, "plan_id": job.plan_id, "exercise_path": exercise_path,
                    "asset_id": asset.id, "content_sha256": asset.content_sha256,
                    "confirmed_revision": asset.confirmed_revision,
                    "authority": attested.get("authority") or "recorded_source_permission",
                    "source_host": attested.get("source_host"),
                    "licence_basis": attested.get("licence_basis"),
                    "attribution": attested.get("attribution"),
                }, sort_keys=True, separators=(",", ":")),
                success="true",
            ))
            submission = submission_of_asset(db, asset)
            if submission is not None:
                transition(submission, DELIVERED, actor=int(scope["doctor_id"]))
        db.commit()
        return {
            "job_id": job.id, "asset_id": asset.id, "exercise_path": exercise_path,
            "edit_count": int(job.edit_count or 0), "video_url": url,
            "media_status": DELIVERED, "replayed": replayed,
        }
    except BaseException:
        db.rollback()
        raise
