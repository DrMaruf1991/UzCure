"""ONE identity for an exercise video: the asset (its bytes) and its exercise association.

ROOT V4 (staging, read-only, 2026-10-11). Video identity lived in seven places:
exercise_library.video_url, .video_content_sha256, .video_content_review,
.video_managed_object_id, exercise_media_registrations, the legacy
exercise_videos table (0 rows on staging) and the plan's own media ledger. A
"shared video" was any row whose canonical name or alias was EXACTLY equal
(asset_discovery.shared_video_candidates); 113 movement names were duplicated
across identities, so the same file was found, or not, by spelling.

Here an asset is its content (sha256), with at most one private managed copy,
and an association states, for one exercise identity AND version, which asset
demonstrates it (optionally a segment of it) and what review decided. A video
shared by two exercises is two reviewed associations to one asset: explicit,
never inferred from a name. Registry data, not tenant data: no clinic scope.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON, CheckConstraint, Column, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint,
)

from app.db.database import Base

REVIEW_STATES = ("approved", "rejected", "pending")
#: Deterministic asset identity of one content hash. The v1221 backfill uses the
#: same namespace (inlined there: a migration never imports application code).
ASSET_NAMESPACE = uuid.UUID("6f1d5c2e-8a43-4f0e-9a51-3c2b7d9e4a18")


def asset_id_for(content_sha256: str) -> str:
    return str(uuid.uuid5(ASSET_NAMESPACE, "media-asset:" + content_sha256))


def _now():
    return datetime.now(timezone.utc)


class MediaAsset(Base):
    __tablename__ = "media_assets"

    id = Column(String(36), primary_key=True)
    content_sha256 = Column(String(64), nullable=False)
    content_type = Column(String(40), nullable=True)
    # The private stored copy (managed_media_objects), once registered.
    managed_object_id = Column(String(36), ForeignKey("managed_media_objects.id"), nullable=True)
    origin = Column(String(40), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)

    __table_args__ = (
        UniqueConstraint("content_sha256", name="uq_media_assets_content_sha256"),
        CheckConstraint("length(content_sha256) = 64", name="ck_media_asset_sha"),
    )


class ExerciseMediaAssociation(Base):
    __tablename__ = "exercise_media_associations"

    id = Column(Integer, primary_key=True)
    exercise_id = Column(String(100), ForeignKey("exercise_library.exercise_id"), nullable=False, index=True)
    exercise_version = Column(Integer, nullable=False)
    asset_id = Column(String(36), ForeignKey("media_assets.id"), nullable=False, index=True)
    # A part of the asset that demonstrates this exercise; NULL = the whole video.
    segment_start_seconds = Column(Numeric(8, 2), nullable=True)
    segment_end_seconds = Column(Numeric(8, 2), nullable=True)
    review_state = Column(String(20), nullable=False)
    # The recorded content review (registry_media_authority shape), when one exists.
    review = Column(JSON, nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)

    __table_args__ = (
        UniqueConstraint("exercise_id", "exercise_version", "asset_id", name="uq_exercise_media_association"),
        CheckConstraint("review_state IN ('approved','rejected','pending')", name="ck_exercise_media_review_state"),
        CheckConstraint(
            "segment_start_seconds IS NULL OR segment_end_seconds IS NULL "
            "OR segment_start_seconds < segment_end_seconds",
            name="ck_exercise_media_segment",
        ),
    )
