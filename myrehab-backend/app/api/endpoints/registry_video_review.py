"""Registry video content review: the reviewer's queue and the recorded decision.

    GET  /api/registry/video-reviews                         the queue
    GET  /api/registry/video-reviews/{exercise_id}           one video under review
    GET  /api/registry/video-reviews/{exercise_id}/content   its managed bytes (full/range/HEAD)
    POST /api/registry/video-reviews/{exercise_id}/decision  approve or reject it

A verified Doctor only (see app/services/registry_video_review.py for why, and
for what is recorded). These routes never infer, import or default a review:
an approval exists only because one Doctor watched the video and decided.
"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.core.exception_handler import AppException
from app.core.messages import MessageKey
from app.db.database import get_db
from app.services import registry_video_review as review

router = APIRouter()

ExerciseId = Path(..., min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.\-]+$")


class VideoReviewDecision(BaseModel):
    """Only the decision and what the reviewer was shown. The file hash, the
    address and the exercise fingerprint are read by the server, never sent."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    expected_revision: str = Field(min_length=16, max_length=64, pattern=r"^[0-9a-f]+$")
    reason: Optional[str] = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _a_rejection_states_why(self) -> "VideoReviewDecision":
        self.reason = (self.reason or "").strip() or None
        if self.decision == "reject" and not self.reason:
            raise ValueError("A rejection states why the video does not demonstrate this exercise.")
        return self


def _playback_base(request: Request) -> Optional[str]:
    """The API origin the reviewer called (the host holding its session cookie)."""
    from app.features.plan_generation.api.media_routes import public_api_origin

    return public_api_origin(request)


def _client_ip(request: Request) -> Optional[str]:
    client = getattr(request, "client", None)
    host = getattr(client, "host", None)
    return str(host) if host else None


@router.get("")
def list_video_reviews(
    request: Request,
    state: Literal["awaiting", "pending", "stale", "hash_missing", "approved", "rejected", "all"] = "awaiting",
    specialty: Optional[str] = Query(None, max_length=50),
    body_region: Optional[str] = Query(None, max_length=50),
    condition: Optional[str] = Query(None, max_length=100),
    q: Optional[str] = Query(None, max_length=120),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, le=100_000),
    db: Session = Depends(get_db),
    reviewer=Depends(require_verified_doctor()),
):
    return review.list_queue(
        db,
        state=state,
        specialty=specialty,
        body_region=body_region,
        condition=condition,
        q=q,
        limit=limit,
        offset=offset,
        playback_base=_playback_base(request),
    )


@router.get("/{exercise_id}")
def get_video_review(
    request: Request,
    exercise_id: str = ExerciseId,
    db: Session = Depends(get_db),
    reviewer=Depends(require_verified_doctor()),
):
    item = review.get_item(db, exercise_id, playback_base=_playback_base(request))
    if item is None:
        raise AppException.not_found(MessageKey.VIDEO_REVIEW_NOT_FOUND)
    return item


@router.post("/{exercise_id}/decision")
def decide_video_review(
    body: VideoReviewDecision,
    request: Request,
    exercise_id: str = ExerciseId,
    db: Session = Depends(get_db),
    reviewer=Depends(require_verified_doctor()),
):
    try:
        outcome, item = review.record_decision(
            db,
            exercise_id=exercise_id,
            decision=body.decision,
            reason=body.reason,
            expected_revision=body.expected_revision,
            reviewer=reviewer,
            ip_address=_client_ip(request),
            playback_base=_playback_base(request),
        )
    except review.VideoReviewNotFound:
        raise AppException.not_found(MessageKey.VIDEO_REVIEW_NOT_FOUND) from None
    except review.VideoReviewHashMissing:
        raise AppException.conflict(MessageKey.VIDEO_REVIEW_HASH_MISSING) from None
    except review.VideoReviewChanged as changed:
        raise AppException.conflict(MessageKey.VIDEO_REVIEW_CHANGED, details=[changed.item]) from None
    if outcome == "recorded":
        # The legacy catalogue cache serves `has_video` from the same gate.
        from app.services.db_exercise_registry import refresh_cache

        refresh_cache(db)
    return {"status": outcome, "item": item}


# The reason an exact refusal carries, by catalogue_media refusal.
_PLAYBACK_REFUSAL_STATUS = {
    "storage_unavailable": 404,
    "review_identity_changed": 409,
    "source_authority_unavailable": 403,
}


@router.api_route("/{exercise_id}/content", methods=["GET", "HEAD"])
def stream_video_review(
    request: Request,
    exercise_id: str = ExerciseId,
    range_header: Optional[str] = Header(None, alias="Range"),
    db: Session = Depends(get_db),
    reviewer=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """The video under review, from its admitted managed object, under current clinic rights.

    The verified Doctor's clinic catalogue principal and current source rights
    are re-admitted for every chunk (native_media_delivery); the authorization
    transaction ends before any filesystem read. Watching records nothing: the
    clinical decision is the explicit POST /decision above.
    """
    from app.features.plan_generation.api.media_routes import (
        byte_range,
        native_authority_session,
        native_store,
    )
    from app.features.plan_generation.infrastructure.catalogue_media import (
        CatalogueMediaUnavailable,
        review_playback_descriptor,
    )
    from app.features.plan_generation.infrastructure.native_media_delivery import verified_delivery

    row = review.eligible_row(db, exercise_id)
    if row is None:
        raise AppException.not_found(MessageKey.VIDEO_REVIEW_NOT_FOUND)
    try:
        descriptor = review_playback_descriptor(db, row=row, clinic_id=clinic_id)
    except CatalogueMediaUnavailable as refused:
        db.rollback()
        raise HTTPException(_PLAYBACK_REFUSAL_STATUS[refused.reason], refused.reason) from None
    # End the authority transaction before any storage IO or client backpressure.
    db.commit()
    start, end, partial = byte_range(range_header, descriptor.content_size)
    headers = {
        "Cache-Control": "private, no-store", "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff", "Content-Disposition": "inline",
        "Content-Length": str(end - start + 1), "Vary": "Cookie, Authorization, X-Clinic-Slug",
    }
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{descriptor.content_size}"
    status = 206 if partial else 200
    # HEAD must refuse exactly as GET does: prove storage is available before answering either.
    store = native_store()
    if request.method == "HEAD":
        return Response(status_code=status, media_type=descriptor.content_type, headers=headers)

    def authorize():
        with native_authority_session() as current:
            current_row = review.eligible_row(current, exercise_id)
            if current_row is None:
                raise PermissionError("The video under review is no longer offered")
            try:
                return review_playback_descriptor(current, row=current_row, clinic_id=clinic_id)
            except CatalogueMediaUnavailable as refused:
                raise PermissionError(refused.reason) from None

    return StreamingResponse(
        verified_delivery(store, descriptor, authorize, start=start, end=end),
        status_code=status, media_type=descriptor.content_type, headers=headers,
    )


_REGISTRATION_REFUSAL_STATUS = {
    "storage_unavailable": 404,
    "content_unmeasured": 409,
    "review_identity_changed": 409,
    "source_authority_unavailable": 403,
}


@router.post("/{exercise_id}/native-object")
def register_video_review_object(
    request: Request,
    exercise_id: str = ExerciseId,
    db: Session = Depends(get_db),
    reviewer=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Register the video under review as a private managed object, under current rights.

    The controlled catalogue registration unit of work (engine catalogue_media):
    the reviewer's clinic must hold a current storage/commercial grant for this
    exact recorded resource and measured bytes, or the request is refused with
    the exact reason -- no grant is ever assumed or created. The server maps the
    stored address onto its private media mount; the client sends nothing but
    the exercise id. Registration records no clinical review.
    """
    import json as _json

    from app.features.plan_generation.api.media_routes import native_store
    from app.features.plan_generation.infrastructure.catalogue_media import (
        ALREADY_REGISTERED,
        CatalogueMediaUnavailable,
        admit_catalogue_registration,
        register_catalogue_object,
        stage_catalogue_object,
    )
    from app.models.audit_log import AuditLog
    from app.services.registry_video_content import (
        MediaLocationError,
        configured_media_base_url,
        stored_relative_path,
    )

    row = review.eligible_row(db, exercise_id)
    if row is None:
        raise AppException.not_found(MessageKey.VIDEO_REVIEW_NOT_FOUND)
    base = _playback_base(request)
    try:
        relative = stored_relative_path(row.video_url, configured_media_base_url())
    except MediaLocationError:
        db.rollback()
        raise HTTPException(409, "source_address_not_local") from None
    try:
        ticket = admit_catalogue_registration(db, row=row, clinic_id=clinic_id)
    except CatalogueMediaUnavailable as refused:
        db.rollback()
        if refused.reason == ALREADY_REGISTERED:
            return {"status": "already_registered", "item": review.get_item(db, exercise_id, playback_base=base)}
        raise HTTPException(_REGISTRATION_REFUSAL_STATUS[refused.reason], refused.reason) from None
    # Admission ends before any filesystem work.
    db.commit()
    try:
        descriptor = stage_catalogue_object(native_store(), ticket, relative)
        object_id, created = register_catalogue_object(db, ticket=ticket, descriptor=descriptor)
    except CatalogueMediaUnavailable as refused:
        db.rollback()
        raise HTTPException(_REGISTRATION_REFUSAL_STATUS[refused.reason], refused.reason) from None
    db.add(
        AuditLog(
            event_type="registry.video_review.register_native_object",
            actor_id=reviewer.id,
            actor_role=str(getattr(reviewer, "role", "") or "doctor"),
            resource_type="exercise_video",
            resource_id=exercise_id,
            action="register_native_object",
            detail=_json.dumps(
                {"content_sha256": ticket.content_sha256, "created": created,
                 "staged_object_unused": None if created else descriptor.object_id},
                sort_keys=True, separators=(",", ":"),
            ),
            ip_address=_client_ip(request),
            success="true",
        )
    )
    db.commit()
    return {"status": "registered" if created else "already_registered",
            "item": review.get_item(db, exercise_id, playback_base=base)}
