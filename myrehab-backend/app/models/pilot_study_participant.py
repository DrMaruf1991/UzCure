"""
Pilot Study Participant Model
==============================
Junction table linking patients to pilot studies.
Tracks enrollment status, withdrawal, and completion.

Migration: v092_missing_models.py (pilot_study_participants table)
See also: 50b760c6da07_audit_v080_clean.py (duplicate creation)
"""

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.db.database import Base


class PilotStudyParticipant(Base):
    __tablename__ = "pilot_study_participants"

    __table_args__ = (UniqueConstraint("study_id", "patient_id", name="uq_study_patient"),)

    id = Column(Integer, primary_key=True, index=True)
    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): clinic_id
    # for direct clinic-scoped filtering. nullable=True to match the migration
    # (NOT NULL deferred until backfill). Added so the ORM model the test harness
    # builds via create_all matches the real (migration-built) schema.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )
    study_id = Column(
        Integer, ForeignKey("pilot_studies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Enrollment tracking
    enrolled_at = Column(DateTime(timezone=True), server_default=func.now())
    status = Column(
        String(20), default="enrolled", index=True
    )  # enrolled, active, completed, withdrawn
    withdrawal_reason = Column(Text, nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    study = relationship("PilotStudy", backref="participants", lazy="joined")
    patient = relationship("Patient", lazy="joined")

    def __repr__(self):
        return f"<PilotStudyParticipant(id={self.id}, study_id={self.study_id}, patient_id={self.patient_id}, status={self.status})>"
