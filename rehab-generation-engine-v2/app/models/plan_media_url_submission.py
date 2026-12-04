"""A doctor-provided video address for one exercise of one plan revision (owner media rules, V3).

One row per Add Video attempt: what the doctor submitted, the authority it
rests on, the lifecycle it reached (media_lifecycle: pending validation,
quarantined with a reason, previewable, confirmed awaiting approval,
delivered) and its audit history. Plan-scoped: nothing here is a registry or
catalogue association, and a quarantined address is never delivered.
"""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String
from sqlalchemy.sql import func

from app.core.encryption import EncryptedText
from app.db.database import Base


class PlanMediaUrlSubmission(Base):
    __tablename__ = "plan_media_url_submissions"
    __table_args__ = (
        Index("ix_plan_media_url_submission_scope", "clinic_id", "job_id", "exercise_path", "created_at"),
    )

    id = Column(String(36), primary_key=True)
    job_id = Column(
        String(36), ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clinic_id = Column(Integer, nullable=False)
    doctor_id = Column(Integer, nullable=False)
    patient_id = Column(Integer, nullable=True)
    exercise_path = Column(String(100), nullable=False)
    # The exercise occurrence (domain/exercise_occurrence) this address is for; a
    # confirmation binds only while that occurrence is still the exercise at the path.
    occurrence_id = Column(String(32), nullable=True)
    exercise_fingerprint = Column(String(64), nullable=False)
    revision = Column(Integer, nullable=False)
    # The address as submitted (encrypted); clients only ever see its host.
    source_url = Column(EncryptedText, nullable=False)
    source_url_sha = Column(String(64), nullable=False)
    source_host = Column(String(255), nullable=False)
    # recorded_source_permission | doctor_attestation
    authority = Column(String(40), nullable=False)
    # media_lifecycle: doctor_url_pending_validation | doctor_url_quarantined |
    # doctor_url_previewable | doctor_url_confirmed_awaiting_approval | delivered
    status = Column(String(48), nullable=False)
    quarantine_reason = Column(String(40), nullable=True)
    attestation = Column(JSON(none_as_null=True), nullable=True)
    # The managed preview asset (plan_generation_media.id) once validation passed.
    asset_id = Column(String(36), nullable=True)
    content_sha256 = Column(String(64), nullable=True)
    # Every transition: [{at, status, reason?, actor}] - the audit history.
    events = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
