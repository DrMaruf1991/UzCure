"""Revision-fenced persistence for imported previews and explicit confirmation."""

from __future__ import annotations

import base64
import copy
import hashlib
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
    managed_media_path,
)
from app.features.plan_generation.domain import GeneratedPlan
from app.features.plan_generation.application.plan_edit_history import record_edit
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.media_ingestion import (
    ImportedMedia,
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
        if (asset.confirmed_at is None and utc(asset.expires_at) <= now) or (
            asset.confirmed_at is not None and "/api" + media_path(job.id, asset.id) not in paths
        ):
            db.delete(asset)
    db.flush()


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
    if job.status != "succeeded" or int(job.edit_count or 0) != revision:
        raise MediaBindingError(
            "The plan changed. Reload it and preview the demonstration on its current version."
        )
    return job


def preview_description(asset: PlanGenerationMedia) -> dict:
    return {
        "asset_id": asset.id,
        "preview_token": asset.preview_token,
        "preview_path": media_path(asset.job_id, asset.id),
        "exercise_path": asset.exercise_path,
        "patient_id": asset.patient_id,
        "edit_count": asset.preview_revision,
        "content_type": asset.content_type,
        "content_size": asset.content_size,
        "expires_at": utc(asset.expires_at).isoformat(),
    }


def prepare_preview(
    db: Session, *, source_url: str, exercise_path: str, **scope
) -> tuple[dict | None, str, ImportedMedia | None]:
    job = owned_job(db, **scope)
    exercise = exercise_at(job.result_json or {}, exercise_path)
    if exercise is None:
        raise MediaBindingError("This exercise is no longer in the plan.")
    fingerprint = exercise_fingerprint(exercise)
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
            PlanGenerationMedia.confirmed_at.is_(None),
            PlanGenerationMedia.expires_at > datetime.now(timezone.utc),
        )
        .first()
    )
    if existing:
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
            return (
                None,
                fingerprint,
                ImportedMedia(
                    base64.b64decode(asset.content_base64, validate=True), asset.content_type
                ),
            )
    return None, fingerprint, None


def persist_preview(
    db: Session,
    *,
    source_url: str,
    exercise_path: str,
    fingerprint: str,
    imported: ImportedMedia,
    lease_id: str | None = None,
    **scope,
) -> dict:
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
    if exercise is None or exercise_fingerprint(exercise) != fingerprint:
        raise MediaBindingError(
            "The exercise changed during import. Preview it again on the current plan."
        )
    existing, _, _ = prepare_preview(
        db, source_url=source_url, exercise_path=exercise_path, **scope
    )
    if existing:
        db.commit()
        return existing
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
        id=str(uuid.uuid4()),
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
    )
    db.add(asset)
    db.commit()
    return preview_description(asset)


async def confirm_preview(
    db: Session,
    *,
    asset_id: str,
    preview_token: str,
    exercise_path: str,
    api_origin: str | None = None,
    **scope,
) -> dict:
    def read_locked():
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
        if asset.confirmed_at is not None:
            if (
                exercise is None
                or not confirmed_media(job.result_json, exercise_path, exercise)
                or not matches_asset(str(exercise.get("video_url") or ""), job.id, asset.id)
            ):
                raise MediaBindingError("This confirmation no longer matches the current plan.")
            return asset, None, exercise["video_url"], int(job.edit_count or 0)
        if job.status != "succeeded" or int(job.edit_count or 0) != scope["revision"]:
            raise MediaBindingError("The plan changed. Reload and preview again.")
        if utc(asset.expires_at) <= datetime.now(timezone.utc):
            raise MediaBindingError("This preview expired. Preview the demonstration again.", 410)
        if asset.previewed_at is None:
            raise MediaBindingError("Open the demonstration preview before confirming it.")
        result = copy.deepcopy(job.result_json or {})
        exercise = exercise_at(result, exercise_path)
        if exercise is None or exercise_fingerprint(exercise) != asset.exercise_fingerprint:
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
        }
        for question in ((result.get("__meta") or {}).get("safety") or {}).get(
            "media_bindings"
        ) or []:
            if question.get("claim_path") == exercise_path:
                question.pop("repreview_url", None)
                question.pop("repreview_expires_at", None)
        record_edit(job.result_json or {}, result, revision=scope["revision"] + 1,
                    doctor_id=scope["doctor_id"], doctor_name=None)
        GeneratedPlan.model_validate(result)
        return asset, result, url, None

    try:
        asset, result, url, revision = await db_in_thread(read_locked)
        replayed = result is None
        if not replayed:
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
            if not replayed:
                asset.confirmed_revision = revision
                asset.confirmed_at = datetime.now(timezone.utc)
            db.commit()

        await db_in_thread(finish)
        return {
            "job_id": scope["job_id"],
            "patient_id": scope["patient_id"],
            "edit_count": revision,
            "asset_id": asset.id,
            "exercise_path": exercise_path,
            "video_url": url,
            "status": "confirmed",
            "replayed": replayed,
        }
    except BaseException:
        await db_in_thread(db.rollback)
        raise
