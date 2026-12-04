"""Authenticated imported video previews and revision-bound confirmation."""

import asyncio
import base64
import hashlib
import re
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_current_user, require_verified_doctor
from app.api.deps.patient_access import assert_patient_access
from app.core.config import get_settings
from app.core.db_thread import db_in_thread
from app.db.database import get_db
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
    model_config = ConfigDict(extra="forbid")
    source_url: str = Field(min_length=8, max_length=8192)
    exercise_path: str = Field(pattern=r"^phases\.\d+\.exercises\.\d+$", max_length=100)
    expected_patient_id: int = Field(gt=0)
    expected_edit_count: int = Field(ge=0)


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview_token: str = Field(min_length=20, max_length=100)
    exercise_path: str = Field(pattern=r"^phases\.\d+\.exercises\.\d+$", max_length=100)
    expected_patient_id: int = Field(gt=0)
    expected_edit_count: int = Field(ge=0)


def _scope(job_id, body, user, clinic_id):
    return dict(
        job_id=job_id,
        doctor_id=user.id,
        clinic_id=clinic_id,
        patient_id=body.expected_patient_id,
        revision=body.expected_edit_count,
    )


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
    try:

        def prepare():
            assert_patient_access(db, user, body.expected_patient_id, clinic_id)
            prepared = prepare_preview(
                db, source_url=body.source_url, exercise_path=body.exercise_path, **scope
            )
            # Do not hold a database transaction while importing remote bytes.
            db.commit()
            return prepared

        existing, fingerprint, imported = await db_in_thread(prepare)
        if existing:
            return existing
        lease_id = await db_in_thread(lambda: reserve_import(db, **scope))
        if imported is None:

            def download():
                try:
                    return import_video(body.source_url)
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
                **scope,
            )
        )
    except MediaBindingError as exc:
        await db_in_thread(db.rollback)
        raise HTTPException(exc.status, str(exc)) from exc
    except (MediaImportError, TimeoutError) as exc:
        await db_in_thread(db.rollback)
        raise HTTPException(
            422,
            "This address could not be imported. Use a direct HTTPS MP4 or WebM video up to 20 MB, or continue without a video.",
        ) from exc
    finally:
        # Cancelling an await cannot terminate an OS resolver/network thread.
        # Retain its capacity lease until TTL when work may still be active.
        if lease_id is not None and (not import_started or import_done.is_set()):
            await db_in_thread(lambda: release_import(db, lease_id))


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


def read_content(
    db: Session, *, job_id: str, asset_id: str, user, clinic_id: int, range_header: str | None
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
    try:
        assert_patient_access(db, user, asset.patient_id, clinic_id)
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
        if job.status != "succeeded" or int(job.edit_count or 0) != asset.preview_revision:
            raise HTTPException(409, "The plan changed. Preview again.")
    start, end, partial = byte_range(range_header, asset.content_size)
    content = base64.b64decode(asset.content_base64, validate=True)
    if (
        len(content) != asset.content_size
        or hashlib.sha256(content).hexdigest() != asset.content_sha256
    ):
        raise HTTPException(500, "The saved demonstration could not be verified")
    if asset.previewed_at is None and start == 0 and end == len(content) - 1:
        asset.previewed_at = datetime.now(timezone.utc)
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
        content[start : end + 1],
        status_code=206 if partial else 200,
        media_type=asset.content_type,
        headers=headers,
    )


@router.get("/jobs/{job_id}/media/{asset_id}/content")
async def video_content(
    job_id: str,
    asset_id: str,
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
        )
    )
