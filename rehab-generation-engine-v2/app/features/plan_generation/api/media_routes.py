"""Authenticated imported video previews and revision-bound confirmation."""

import asyncio
import base64
import hashlib
import json
import re
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, Query
from fastapi.responses import StreamingResponse
from contextlib import contextmanager
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_current_user, require_verified_doctor
from app.api.deps.patient_access import assert_patient_access
from app.core.config import get_settings
from app.core.db_thread import db_in_thread
from app.db.database import get_db
from app.features.plan_generation.domain.media_lifecycle import DOCTOR_URL_QUARANTINED
from app.features.plan_generation.infrastructure.doctor_media_url import (
    DoctorAttestation,
    open_submission,
    submission_view,
    transition,
)
from app.features.plan_generation.infrastructure.media_ingestion import (
    MediaImportError,
    import_video,
)
from app.features.plan_generation.infrastructure.media_service import (
    MediaBindingError,
    confirm_preview,
    matches_asset,
    persist_preview,
    prepare_preview,
    utc,
)
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.features.plan_generation.infrastructure.media_capacity import (
    reserve_import,
    release_import,
)

router = APIRouter()


class PreviewRequest(BaseModel):
    """Doctor Add Video: an address plus, when no source rights are recorded for
    it, the doctor's attestation of its licence (doctor_media_url)."""

    model_config = ConfigDict(extra="forbid")
    source_url: str = Field(min_length=8, max_length=8192)
    permission_resource_id: str | None = Field(default=None, min_length=1, max_length=100)
    attestation: DoctorAttestation | None = None
    exercise_path: str = Field(pattern=r"^phases\.\d+\.exercises\.\d+$", max_length=100)
    expected_patient_id: int = Field(gt=0)
    expected_edit_count: int = Field(ge=0)


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview_token: str = Field(min_length=20, max_length=100)
    exercise_path: str = Field(pattern=r"^phases\.\d+\.exercises\.\d+$", max_length=100)
    expected_patient_id: int = Field(gt=0)
    expected_edit_count: int = Field(ge=0)


class CandidatePreviewRequest(BaseModel):
    """An opaque managed association selector, never a source address or rights claim."""
    model_config = ConfigDict(extra='forbid')
    exercise_path: str = Field(pattern=r'^phases\.\d+\.exercises\.\d+$', max_length=100)
    expected_patient_id: int = Field(gt=0)
    expected_edit_count: int = Field(ge=0)
    expected_master_revision: str | None = Field(pattern=r'^[0-9a-f]{64}$')


def _scope(job_id, body, user, clinic_id):
    return dict(
        job_id=job_id,
        doctor_id=user.id,
        clinic_id=clinic_id,
        patient_id=body.expected_patient_id,
        revision=body.expected_edit_count,
    )


@router.get("/jobs/{job_id}/media/candidates")
async def video_candidates(
    job_id: str,
    exercise_path: str = Query(pattern=r"^phases\.\d+\.exercises\.\d+$", max_length=100),
    expected_patient_id: int = Query(gt=0),
    expected_edit_count: int = Query(ge=0),
    user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    from app.features.plan_generation.infrastructure.media_service import shared_video_review_candidates
    def read():
        assert_patient_access(db, user, expected_patient_id, clinic_id)
        return shared_video_review_candidates(
            db, exercise_path=exercise_path, job_id=job_id, doctor_id=user.id,
            clinic_id=clinic_id, patient_id=expected_patient_id, revision=expected_edit_count,
        )
    try:
        return client_safe_media(await db_in_thread(read))
    except MediaBindingError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post("/jobs/{job_id}/media/preview", status_code=201)
async def preview_video(
    job_id: str,
    body: PreviewRequest,
    user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    scope = _scope(job_id, body, user, clinic_id)
    lease_id = None
    import_started = False
    import_done = threading.Event()
    submission_id = None
    try:

        def open_attempt():
            # VALIDATE BEFORE ANY BYTE (owner media rules, V3): the authority
            # (recorded source rights, else the doctor's attestation) is decided
            # and recorded first; a refused attempt is quarantined, never fetched.
            assert_patient_access(db, user, body.expected_patient_id, clinic_id)
            submission = open_submission(
                db, source_url=body.source_url, exercise_path=body.exercise_path,
                attestation=body.attestation, resource_selector=body.permission_resource_id, **scope
            )
            view = submission_view(submission)
            db.commit()
            return submission.id, view

        submission_id, attempt = await db_in_thread(open_attempt)
        if attempt["status"] == DOCTOR_URL_QUARANTINED:
            return _quarantined(attempt)

        def prepare():
            assert_patient_access(db, user, body.expected_patient_id, clinic_id)
            prepared = prepare_preview(
                db, source_url=body.source_url, exercise_path=body.exercise_path,
                resource_selector=body.permission_resource_id, submission_id=submission_id, **scope
            )
            permission_deadline = None
            if prepared[0] is None and prepared[2] is None and attempt["authority"] != "doctor_attestation":
                from app.features.plan_generation.infrastructure.media_permissions import source_download_deadline

                permission_deadline = source_download_deadline(
                    db, source_url=body.source_url, fingerprint=prepared[1], scope=scope,
                    resource_selector=body.permission_resource_id,
                )
            # Do not hold a database transaction while importing remote bytes.
            db.commit()
            return prepared, permission_deadline

        prepared, permission_deadline = await db_in_thread(prepare)
        existing, fingerprint, imported = prepared
        if existing:
            return existing
        lease_id = await db_in_thread(lambda: reserve_import(db, **scope))
        if imported is None:

            def download():
                try:
                    from app.features.plan_generation.infrastructure.media_permissions import canonical_source

                    source, admitted_digest = canonical_source(body.source_url)
                    return import_video(
                        source,
                        permitted_source_sha256=admitted_digest,
                        permission_expires_at=permission_deadline,
                    )
                finally:
                    import_done.set()

            import_started = True
            imported = await asyncio.wait_for(asyncio.to_thread(download), timeout=36)
        return await db_in_thread(
            lambda: persist_preview(
                db,
                source_url=body.source_url,
                exercise_path=body.exercise_path,
                fingerprint=fingerprint,
                imported=imported,
                lease_id=lease_id,
                resource_selector=body.permission_resource_id,
                submission_id=submission_id,
                **scope,
            )
        )
    except MediaBindingError as exc:
        await db_in_thread(db.rollback)
        raise HTTPException(exc.status, str(exc)) from exc
    except (MediaImportError, TimeoutError) as exc:
        await db_in_thread(db.rollback)
        reason = getattr(exc, "reason", None) or "not_playable"
        if submission_id is not None:
            # The address failed an automatic check: quarantined with that
            # check, never delivered; the exercise is untouched.
            return _quarantined(await db_in_thread(lambda: _quarantine(db, submission_id, reason, scope)))
        raise HTTPException(
            422,
            "This address could not be imported. Use a direct HTTPS MP4 or WebM video up to 20 MB, or continue without a video.",
        ) from exc
    finally:
        # Cancelling an await cannot terminate an OS resolver/network thread.
        # Retain its capacity lease until TTL when work may still be active.
        if lease_id is not None and (not import_started or import_done.is_set()):
            await db_in_thread(lambda: release_import(db, lease_id))


@router.post('/jobs/{job_id}/media/candidates/{candidate_id}/preview', status_code=201)
async def preview_catalogue_video(
    job_id: str, candidate_id: str, body: CandidatePreviewRequest,
    user=Depends(require_verified_doctor()), clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    from app.features.plan_generation.infrastructure.media_service import preview_catalogue_candidate
    if not re.fullmatch(r'[0-9a-f]{64}', candidate_id):
        raise HTTPException(422, 'Invalid demonstration candidate selector')
    def admit():
        assert_patient_access(db, user, body.expected_patient_id, clinic_id)
        return preview_catalogue_candidate(db, candidate_id=candidate_id, exercise_path=body.exercise_path,
            expected_master_revision=body.expected_master_revision, **_scope(job_id, body, user, clinic_id))
    try:
        return client_safe_media(await db_in_thread(admit))
    except MediaBindingError as exc:
        await db_in_thread(db.rollback)
        raise HTTPException(exc.status, str(exc)) from exc


_QUARANTINE_MESSAGE = (
    "This address could not be used. Use a direct HTTPS MP4 or WebM video up to 20 MB "
    "whose licence permits showing it to this patient, or continue without a video."
)


def _quarantine(db, submission_id, reason, scope):
    from app.features.plan_generation.infrastructure.doctor_media_url import submission_for

    submission = submission_for(db, submission_id, **scope)
    transition(submission, DOCTOR_URL_QUARANTINED, actor=int(scope["doctor_id"]), reason=reason)
    view = submission_view(submission)
    db.commit()
    return view


def _quarantined(view):
    """422 for a quarantined Add Video attempt: the reason and the attempt, never its address."""
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=422, content={
        "detail": _QUARANTINE_MESSAGE, "media_status": DOCTOR_URL_QUARANTINED,
        "quarantine_reason": view["quarantine_reason"], "submission": view,
    })


_RAW_ADDRESS_KEYS = frozenset({"source_url", "source_page_url", "media_source_url", "video_url"})


def client_safe_media(value):
    """A media API response with every raw source address removed (V-SEC, V3).

    A client may only ever receive this API's own authenticated media paths
    (`/plans/jobs/{job}/media/{asset}/content`, playback handles). A raw
    external address or a public /media/exercise-videos/ alias is dropped here,
    whatever produced it; the server keeps the address in its encrypted rows.
    """
    from app.features.plan_generation.application.media_binding import managed_media_path

    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in _RAW_ADDRESS_KEYS and isinstance(item, str) and item and managed_media_path(item) is None:
                continue
            out[key] = client_safe_media(item)
        return out
    if isinstance(value, list):
        return [client_safe_media(item) for item in value]
    return value


_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")


def public_api_origin(request) -> str | None:
    """The HTTPS API origin this request reached, if it is on our own domain.

    nginx forwards `Host` and `X-Forwarded-Proto` (infra snippets/api-proxy.conf),
    so a confirmed demonstration is addressed on the API host the doctor used
    (api.uzcure.com, api-staging.uzcure.com) - the host that holds the session
    cookie and serves the bytes. Anything else (another domain, cleartext, a
    port or userinfo, local development) returns None and the caller keeps the
    configured base.
    """
    headers = request.headers
    proto = str(headers.get("x-forwarded-proto") or request.url.scheme or "").split(",")[0]
    host = str(headers.get("host") or "").strip().lower()
    configured = str(getattr(get_settings(), "APP_DOMAIN", "") or "").strip().lower().lstrip(".")
    # The registrable parent of the configured domain: staging configures its
    # WEB host (staging.uzcure.com), whose API host api-staging.uzcure.com is a
    # sibling, not a subdomain (refused live on staging, 2026-09-29).
    domain = ".".join(configured.split(".")[-2:])
    if proto.strip().lower() != "https" or domain.count(".") != 1 or not _HOST.fullmatch(host):
        return None
    if host != domain and not host.endswith("." + domain):
        return None
    return f"https://{host}"


@router.get("/jobs/{job_id}/media/submissions")
async def video_submissions(
    job_id: str,
    expected_patient_id: int = Query(gt=0),
    expected_edit_count: int = Query(ge=0),
    exercise_path: str | None = Query(default=None, pattern=r"^phases\.\d+\.exercises\.\d+$", max_length=100),
    user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    """The doctor's Add Video attempts on this plan, newest first (media lifecycle, V3).

    Each names its status (doctor_url_pending_validation / doctor_url_quarantined
    with quarantine_reason / doctor_url_previewable /
    doctor_url_confirmed_awaiting_approval / delivered), the source host, the
    attested licence and its audit events; never the address itself.
    """
    from app.features.plan_generation.infrastructure.doctor_media_url import submissions_for_exercise

    def read():
        assert_patient_access(db, user, expected_patient_id, clinic_id)
        try:
            return {"submissions": submissions_for_exercise(
                db, exercise_path=exercise_path, job_id=job_id, doctor_id=user.id, clinic_id=clinic_id,
                patient_id=expected_patient_id, revision=expected_edit_count,
            )}
        finally:
            db.rollback()

    try:
        return client_safe_media(await db_in_thread(read))
    except MediaBindingError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post("/jobs/{job_id}/media/{asset_id}/approve-delivery")
async def approve_video_delivery(
    job_id: str,
    asset_id: str,
    body: ConfirmRequest,
    request: Request,
    user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    """The recorded media-specific approval of a video added after plan approval (owner rule 6)."""
    from app.features.plan_generation.infrastructure.media_service import approve_media_delivery

    def approve():
        assert_patient_access(db, user, body.expected_patient_id, clinic_id)
        return approve_media_delivery(
            db, asset_id=asset_id, exercise_path=body.exercise_path,
            api_origin=public_api_origin(request), **_scope(job_id, body, user, clinic_id),
        )

    try:
        return client_safe_media(await db_in_thread(approve))
    except MediaBindingError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post("/jobs/{job_id}/media/{asset_id}/confirm")
async def confirm_video(
    job_id: str,
    asset_id: str,
    body: ConfirmRequest,
    request: Request,
    user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    await db_in_thread(lambda: assert_patient_access(db, user, body.expected_patient_id, clinic_id))
    try:
        return await confirm_preview(
            db,
            asset_id=asset_id,
            preview_token=body.preview_token,
            exercise_path=body.exercise_path,
            api_origin=public_api_origin(request),
            **_scope(job_id, body, user, clinic_id),
        )
    except MediaBindingError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


def byte_range(value: str | None, size: int) -> tuple[int, int, bool]:
    if not value:
        return 0, size - 1, False
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", value.strip())
    if not match or not any(match.groups()):
        raise HTTPException(416, "Unsupported range", headers={"Content-Range": f"bytes */{size}"})
    start_text, end_text = match.groups()
    if not start_text:
        length = int(end_text)
        start, end = max(0, size - length), size - 1
        if length == 0:
            start = size
    else:
        start, end = int(start_text), min(int(end_text) if end_text else size - 1, size - 1)
    if start >= size or end < start:
        raise HTTPException(
            416, "Range outside video", headers={"Content-Range": f"bytes */{size}"}
        )
    return start, end, True


def _authorized_content(
    db: Session, *, job_id: str, asset_id: str, user, clinic_id: int
):
    # Content is deferred: authorization and exact published plan binding are
    # checked before encrypted media bytes are loaded into memory.
    asset = (
        db.query(PlanGenerationMedia)
        .filter(
            PlanGenerationMedia.id == asset_id,
            PlanGenerationMedia.job_id == job_id,
            PlanGenerationMedia.clinic_id == clinic_id,
        )
        .first()
    )
    if asset is None:
        raise HTTPException(404, "Demonstration not found")
    owner = user.role == "doctor" and user.id == asset.doctor_id
    try:
        if asset.patient_id is not None:
            assert_patient_access(db, user, asset.patient_id, clinic_id)
        elif not owner:
            raise HTTPException(404, "Demonstration not found")
    except HTTPException as exc:
        if exc.status_code in (403, 404):
            raise HTTPException(404, "Demonstration not found") from exc
        raise
    job = (
        db.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.id == job_id,
            PlanGenerationJob.clinic_id == clinic_id,
            PlanGenerationJob.patient_id == asset.patient_id,
        )
        .first()
    )
    if job is None:
        raise HTTPException(404, "Demonstration not found")
    owner = user.role == "doctor" and user.id == asset.doctor_id
    if not owner:
        published = (
            db.query(PlanExercise.video_url)
            .select_from(RehabPlan)
            .join(PlanExercise, PlanExercise.plan_id == RehabPlan.id)
            .filter(
                RehabPlan.id == job.plan_id,
                RehabPlan.clinic_id == clinic_id,
                RehabPlan.patient_id == asset.patient_id,
                RehabPlan.is_approved.is_(True),
                RehabPlan.status.in_(("delivered", "active", "paused", "completed", "expired")),
                PlanExercise.video_url.isnot(None),
            )
            .all()
            if asset.confirmed_at is not None
            else None
        )
        if not published or not any(
            matches_asset(value[0], job_id, asset_id) for value in published
        ):
            raise HTTPException(404, "Demonstration not found")
    if asset.confirmed_at is None:
        if utc(asset.expires_at) <= datetime.now(timezone.utc):
            raise HTTPException(410, "This preview expired")
        from app.features.plan_generation.infrastructure.media_service import MEDIA_JOB_STATUSES

        if job.status not in MEDIA_JOB_STATUSES or int(job.edit_count or 0) != asset.preview_revision:
            raise HTTPException(409, "The plan changed. Preview again.")
        from app.features.plan_generation.infrastructure.media_service import _matches_target, exercise_at
        try:
            if not _matches_target(asset, job.result_json or {}, asset.exercise_path,
                                   exercise_at(job.result_json or {}, asset.exercise_path)):
                raise HTTPException(409, 'The exercise or clinical master changed. Preview again.')
        except MediaBindingError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
    from app.features.plan_generation.infrastructure.media_permissions import authorize_asset

    permission_scope = dict(job_id=job_id, doctor_id=asset.doctor_id, clinic_id=clinic_id,
                            patient_id=asset.patient_id, revision=int(job.edit_count or 0))
    try:
        _, admitted_request = authorize_asset(db, asset=asset, scope=permission_scope, recipient=not owner)
    except MediaBindingError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    return asset, job, owner, permission_scope, admitted_request


@contextmanager
def native_authority_session():
    # Every chunk re-enters actual RLS under the request's authenticated context.
    # Release this transaction before filesystem IO or client backpressure.
    from app.db.database import SessionLocal
    from app.db.rls_session import mark_web_session
    with SessionLocal() as db:
        mark_web_session(db)
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise


def native_store():
    from app.core.managed_media_storage import NativeMediaStore, MediaStorageError
    settings = get_settings()
    if not settings.NATIVE_MEDIA_SOURCE_ROOT or not settings.NATIVE_MEDIA_OBJECT_ROOT:
        raise HTTPException(503, "Private native media storage is not configured")
    try:
        return NativeMediaStore(settings.NATIVE_MEDIA_SOURCE_ROOT, settings.NATIVE_MEDIA_OBJECT_ROOT)
    except MediaStorageError as exc:
        raise HTTPException(503, "Private native media storage is unavailable") from exc


def _native_descriptor(db, *, job_id, asset_id, user, clinic_id):
    from app.core.registry_media_authority import registry_media_review
    from app.models.exercise_library import ExerciseLibrary
    from app.models.managed_media_object import ManagedMediaObject
    from app.models.source_permission import SourcePermissionResource
    asset, _, _, _, admitted = _authorized_content(
        db, job_id=job_id, asset_id=asset_id, user=user, clinic_id=clinic_id,
    )
    from app.features.plan_generation.infrastructure.media_service import _current_registry_review
    try:
        _current_registry_review(db, asset)
    except MediaBindingError as exc:
        raise HTTPException(404, 'Demonstration not found') from exc
    obj = db.query(ManagedMediaObject).filter_by(id=asset.managed_object_id).populate_existing().one_or_none()
    registry = db.query(ExerciseLibrary).filter(
        ExerciseLibrary.exercise_id == asset.registry_exercise_id, *ExerciseLibrary.offerable(),
    ).populate_existing().one_or_none()
    resource = (db.query(SourcePermissionResource).filter_by(id=obj.permission_resource_id).one_or_none()
                if obj is not None else None)
    if (asset.storage_kind != "native" or obj is None or registry is None or resource is None
            or registry_media_review(registry) != asset.registry_content_review
            or obj.clinic_id not in (None, clinic_id)
            or obj.content_sha256 != asset.content_sha256
            or obj.content_size != asset.content_size or obj.content_type != asset.content_type
            or obj.source_uri_sha256 != asset.source_url_sha
            or obj.resource_version != admitted.resource_version
            or any(getattr(resource, key) != getattr(admitted, key) for key in (
                "source_id", "dataset_id", "resource_id", "resource_version", "source_uri_sha256"))
            or resource.content_sha256 not in (None, asset.content_sha256)):
        raise HTTPException(404, "Demonstration not found")
    try:
        return obj.to_descriptor()
    except (ValueError, TypeError) as exc:
        raise HTTPException(500, "The saved demonstration could not be verified") from exc


def _content_headers(start, end, size, partial):
    headers = {
        "Cache-Control": "private, no-store", "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff", "Content-Disposition": "inline",
        "Content-Length": str(end-start+1), "Vary": "Cookie, Authorization, X-Clinic-Slug",
    }
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return headers


def read_content(
    db: Session, *, job_id: str, asset_id: str, user, clinic_id: int,
    range_header: str | None, head: bool = False,
    expected_identity: dict | None = None, principal_check=None,
):
    """Serve authorized bytes. Never records the Doctor's inspection.

    `expected_identity` (a playback handle's binding) must equal the asset's
    current storage kind, digest and clinical-review identity. `principal_check`
    re-validates the principal's current clinic access in every fresh native
    authority transaction, before each emitted chunk.
    """
    from app.features.plan_generation.infrastructure.media_permissions import authorize_asset

    asset, job, owner, permission_scope, _ = _authorized_content(
        db, job_id=job_id, asset_id=asset_id, user=user, clinic_id=clinic_id,
    )
    if expected_identity is not None:
        from app.features.plan_generation.infrastructure.media_playback import asset_identity

        if asset_identity(asset) != expected_identity:
            raise HTTPException(404, "Demonstration not found")
    start, end, partial = byte_range(range_header, asset.content_size)
    if asset.storage_kind == "native":
        descriptor = _native_descriptor(db, job_id=job_id, asset_id=asset_id, user=user, clinic_id=clinic_id)
        db.commit()
        headers = _content_headers(start, end, descriptor.content_size, partial)
        if head:
            return Response(status_code=206 if partial else 200, media_type=descriptor.content_type, headers=headers)
        store = native_store()
        def authorize():
            with native_authority_session() as current:
                if principal_check is not None:
                    principal_check(current)
                return _native_descriptor(current, job_id=job_id, asset_id=asset_id, user=user, clinic_id=clinic_id)
        def chunks():
            from app.features.plan_generation.infrastructure.native_media_delivery import verified_delivery
            # No read, complete or partial, records Doctor inspection; only the
            # explicit inspection action does (media_service.record_inspection).
            yield from verified_delivery(store, descriptor, authorize, start=start, end=end)
        return StreamingResponse(chunks(), status_code=206 if partial else 200,
                                 media_type=descriptor.content_type, headers=headers)
    content = base64.b64decode(asset.content_base64, validate=True)
    if (
        len(content) != asset.content_size
        or hashlib.sha256(content).hexdigest() != asset.content_sha256
    ):
        raise HTTPException(500, "The saved demonstration could not be verified")
    try:
        authorize_asset(db, asset=asset, scope=permission_scope, content=content, recipient=not owner)
    except MediaBindingError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    # A whole-object read (including a media element's `bytes=0-`) is not the
    # Doctor's inspection; only media_service.record_inspection records it.
    # The response owns these verified in-memory bytes. Release authority and
    # patient locks before sending them to a potentially slow client.
    content_type = asset.content_type
    db.commit()
    headers = {
        "Cache-Control": "private, no-store",
        "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "inline",
        "Content-Length": str(end - start + 1),
        "Vary": "Cookie, Authorization, X-Clinic-Slug",
    }
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{len(content)}"
    return Response(
        b"" if head else content[start : end + 1],
        status_code=206 if partial else 200,
        media_type=content_type,
        headers=headers,
    )


@router.api_route("/jobs/{job_id}/media/{asset_id}/content", methods=["GET", "HEAD"])
async def video_content(
    job_id: str,
    asset_id: str,
    request: Request,
    range_header: str | None = Header(None, alias="Range"),
    user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    return await db_in_thread(
        lambda: read_content(
            db,
            job_id=job_id,
            asset_id=asset_id,
            user=user,
            clinic_id=clinic_id,
            range_header=range_header,
            head=request.method == "HEAD",
        )
    )


@router.post("/jobs/{job_id}/media/{asset_id}/inspect")
async def inspect_video(
    job_id: str,
    asset_id: str,
    body: ConfirmRequest,
    user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    """The owning Doctor's explicit inspection of one exact preview.

    The only way `previewed_at` is recorded; confirmation requires it. Bound to
    the preview token, exercise path, patient and plan revision.
    """
    from app.features.plan_generation.infrastructure.media_service import record_inspection

    def record():
        assert_patient_access(db, user, body.expected_patient_id, clinic_id)
        return record_inspection(
            db, asset_id=asset_id, preview_token=body.preview_token,
            exercise_path=body.exercise_path, **_scope(job_id, body, user, clinic_id),
        )

    try:
        return await db_in_thread(record)
    except MediaBindingError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post("/jobs/{job_id}/media/{asset_id}/playback")
async def issue_playback(
    job_id: str,
    asset_id: str,
    user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    """Issue a short-lived playback handle for a media element.

    An ordinary API call (it carries X-Clinic-Slug and the CSRF token) that
    runs the complete content authorization first. The handle is a selector
    for exactly this principal, session, clinic, job, asset and asset identity;
    every read presenting it re-authorizes (media_playback.py).
    """
    from app.features.plan_generation.infrastructure.media_playback import (
        PlaybackBinding, asset_identity, issue_handle,
    )

    session_id = getattr(user, "current_session_id", None)
    if not isinstance(session_id, int) or session_id <= 0:
        raise HTTPException(401, "A signed-in browser session is required for playback")

    def authorize():
        asset, *_ = _authorized_content(db, job_id=job_id, asset_id=asset_id, user=user, clinic_id=clinic_id)
        if asset.storage_kind == "native":
            _native_descriptor(db, job_id=job_id, asset_id=asset_id, user=user, clinic_id=clinic_id)
        identity = asset_identity(asset)
        from app.features.plan_generation.infrastructure.catalogue_candidate_admission import segment_for
        segment = segment_for(asset)
        db.commit()
        return identity, segment

    identity, segment = await db_in_thread(authorize)
    handle, expires_at = issue_handle(PlaybackBinding(
        user_id=int(user.id), session_id=session_id, clinic_id=int(clinic_id),
        job_id=job_id, asset_id=asset_id, **identity,
    ))
    return Response(
        content=json.dumps({
            "playback_path": f"/plans/media/playback/{handle}",
            "expires_at": expires_at.isoformat(),
            "segment": segment,
        }),
        media_type="application/json",
        headers={"Cache-Control": "private, no-store"},
    )


_PLAYBACK_SITES = {"same-origin", "same-site"}


async def playback_session_user(handle: str, request: Request, db: Session = Depends(get_db)):
    """Authenticate a media-element read: the handle selects, the session authorizes.

    Requires the SAME live session cookie the handle was issued to. The clinic
    comes from the handle (a media element cannot send X-Clinic-Slug) and the
    session is authenticated in exactly that clinic by the one session
    authentication (authenticate_session_in_clinic: signed token, live session,
    token clinic agreement, RLS identity). Refusals are 401 (no or invalid
    session) or 404 (anything else), never revealing whether media exists.
    """
    from app.api.deps import authenticate_session_in_clinic
    from app.core.config import settings
    from app.core.security import decode_token, parse_positive_int_claim
    from app.features.plan_generation.infrastructure.media_playback import HANDLE_PATTERN, open_handle
    from app.models.clinic import Clinic

    not_found = HTTPException(404, "Demonstration not found")
    # Sec-Fetch-Site is set by the browser and cannot be forged by a page. A
    # cross-site page or a direct navigation is refused. When the header is
    # absent (a non-browser client or an older browser) the request is decided
    # by the session cookie alone, which such a client must already hold:
    # refusing it would add no protection and would break older browsers.
    site = request.headers.get("sec-fetch-site")
    if site is not None and site not in _PLAYBACK_SITES:
        raise not_found
    if not re.fullmatch(HANDLE_PATTERN, handle):
        raise not_found
    binding = open_handle(handle)
    if binding is None:
        raise not_found
    token = request.cookies.get(settings.COOKIE_NAME_ACCESS) or request.cookies.get("access_token")
    if not token:
        raise HTTPException(401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    payload = decode_token(token)
    try:
        subject = parse_positive_int_claim(payload["sub"])
        session_id = parse_positive_int_claim(payload["sid"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    if subject != binding.user_id or session_id != binding.session_id:
        raise not_found

    def bound_clinic():
        return db.query(Clinic).filter(Clinic.id == binding.clinic_id, Clinic.is_active.is_(True)).first()

    clinic = await db_in_thread(bound_clinic)
    if clinic is None:
        raise not_found
    user = await authenticate_session_in_clinic(request, token, db, clinic)
    return user, binding, clinic


@router.api_route("/media/playback/{handle}", methods=["GET", "HEAD"])
async def playback_content(
    request: Request,
    range_header: str | None = Header(None, alias="Range"),
    principal=Depends(playback_session_user),
    db: Session = Depends(get_db),
):
    """Bytes for a media element, selected by a playback handle.

    The principal's current access to the handle's clinic is re-validated on
    every request and before every native chunk, regardless of any feature
    flag, and the complete content authorization runs as on the content route.
    """
    from app.api.deps.tenant import build_user_clinic_access_context

    user, binding, clinic = principal

    def current_access(session):
        try:
            build_user_clinic_access_context(session, user, clinic, require_access=True)
        except HTTPException as exc:
            raise HTTPException(404, "Demonstration not found") from exc

    def read():
        current_access(db)
        return read_content(
            db, job_id=binding.job_id, asset_id=binding.asset_id, user=user,
            clinic_id=binding.clinic_id, range_header=range_header,
            head=request.method == "HEAD",
            expected_identity={
                "storage_kind": binding.storage_kind,
                "content_sha256": binding.content_sha256,
                "review_identity": binding.review_identity,
            },
            principal_check=current_access,
        )

    try:
        response = await db_in_thread(read)
    except HTTPException as exc:
        if exc.status_code in (403, 409, 410):
            raise HTTPException(404, "Demonstration not found") from exc
        raise
    response.headers["Cross-Origin-Resource-Policy"] = "same-site"
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Cookie, Sec-Fetch-Site"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response
