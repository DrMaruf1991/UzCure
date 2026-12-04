"""Durable, encrypted media previews bound to one clinician's plan revision."""

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String
from sqlalchemy.orm import deferred
from sqlalchemy.sql import func

from app.core.encryption import EncryptedText
from app.db.database import Base


class PlanGenerationMedia(Base):
    __tablename__ = "plan_generation_media"
    __table_args__ = (
        Index("ix_plan_media_scope", "clinic_id", "doctor_id", "job_id", "preview_revision"),
        CheckConstraint(
            "(storage_kind='encrypted_inline' AND content_base64 IS NOT NULL "
            "AND managed_object_id IS NULL AND patient_id IS NOT NULL "
            "AND registry_exercise_id IS NULL AND registry_content_review IS NULL) OR "
            "(storage_kind='native' AND content_base64 IS NULL AND managed_object_id IS NOT NULL "
            "AND registry_exercise_id IS NOT NULL AND registry_content_review IS NOT NULL "
            "AND substr(trim(CAST(registry_content_review AS TEXT)),1,1)='{')",
            name="ck_plan_media_storage_representation",
        ),
    )

    id = Column(String(36), primary_key=True)
    # Indexed for the cascade from plan_generation_jobs (v1211).
    job_id = Column(
        String(36), ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clinic_id = Column(Integer, nullable=False)
    doctor_id = Column(Integer, nullable=False)
    patient_id = Column(Integer, nullable=True)
    exercise_path = Column(String(100), nullable=False)
    exercise_fingerprint = Column(String(64), nullable=False)
    preview_revision = Column(Integer, nullable=False)
    confirmed_revision = Column(Integer, nullable=True)
    source_url = Column(EncryptedText, nullable=False)
    source_url_sha = Column(String(64), nullable=False)
    preview_token = Column(EncryptedText, nullable=False)
    content_type = Column(String(40), nullable=False)
    content_sha256 = Column(String(64), nullable=False)
    content_size = Column(Integer, nullable=False)
    # Deferred so listing/checking a binding does not load video bytes. The
    # importer caps decoded content at 20 MiB before this encrypted write.
    content_base64 = deferred(Column(EncryptedText, nullable=True))
    storage_kind = Column(String(20), nullable=False, default="encrypted_inline", server_default="encrypted_inline")
    managed_object_id = Column(String(36), ForeignKey("managed_media_objects.id"), nullable=True)
    registry_exercise_id = Column(String(100), ForeignKey("exercise_library.exercise_id"), nullable=True)
    registry_content_review = Column(JSON(none_as_null=True), nullable=True)
    # Explicit Doctor catalogue admission. NULL on historical/worker/URL media;
    # a new association carries its complete immutable source tuple.
    registry_media_association_id = Column(Integer, ForeignKey("exercise_media_associations.id"), nullable=True)
    registry_exercise_version = Column(Integer, nullable=True)
    registry_media_asset_id = Column(String(36), ForeignKey("media_assets.id"), nullable=True)
    registry_media_candidate_id = Column(String(64), nullable=True)
    segment_start_seconds = Column(Numeric(8, 2), nullable=True)
    segment_end_seconds = Column(Numeric(8, 2), nullable=True)
    exercise_identity_contract = Column(String(40), nullable=True)
    preview_master_revision = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=False)
    previewed_at = Column(DateTime(timezone=True), nullable=True)
    confirmed_at = Column(DateTime(timezone=True), nullable=True)
    # A DOCTOR-PROVIDED ADDRESS WITHOUT RECORDED SOURCE RIGHTS (owner media
    # rules, V3): the authority this inline asset rests on is the doctor's
    # recorded attestation (licence basis, attribution, permission to store and
    # show it to this patient) plus the automatic checks it passed. NULL for
    # every asset admitted under recorded source permission or a native
    # registry object. Server-written at preview; never client-supplied.
    doctor_attestation = Column(JSON(none_as_null=True), nullable=True)
