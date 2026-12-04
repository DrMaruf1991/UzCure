"""Durable, encrypted media previews bound to one clinician's plan revision."""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import deferred
from sqlalchemy.sql import func

from app.core.encryption import EncryptedText
from app.db.database import Base


class PlanGenerationMedia(Base):
    __tablename__ = "plan_generation_media"
    __table_args__ = (
        Index("ix_plan_media_scope", "clinic_id", "doctor_id", "job_id", "preview_revision"),
    )

    id = Column(String(36), primary_key=True)
    job_id = Column(
        String(36), ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"), nullable=False
    )
    clinic_id = Column(Integer, nullable=False)
    doctor_id = Column(Integer, nullable=False)
    patient_id = Column(Integer, nullable=False)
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
    content_base64 = deferred(Column(EncryptedText, nullable=False))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=False)
    previewed_at = Column(DateTime(timezone=True), nullable=True)
    confirmed_at = Column(DateTime(timezone=True), nullable=True)
