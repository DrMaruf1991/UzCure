"""
Adverse Event Model (NEW - Audit Recommendation)
=================================================
Pharmacovigilance-style safety monitoring.
Aggregates safety signals across the system for Editorial Board review.
"""

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, JSON, Boolean

from app.core.encryption import EncryptedText
from sqlalchemy.sql import func

from app.db.database import Base


class AdverseEvent(Base):
    __tablename__ = "adverse_events"

    id = Column(Integer, primary_key=True, index=True)
    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): clinic_id
    # for direct clinic-scoped filtering. nullable=True to match the migration
    # (NOT NULL deferred until backfill). Added so the ORM model the test harness
    # builds via create_all matches the real (migration-built) schema.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # ===== EVENT IDENTIFICATION =====
    event_code = Column(String(50), unique=True, nullable=False, index=True)
    # Example: "AE-2026-00142"

    # ===== LINKS =====
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    exercise_id = Column(
        Integer, ForeignKey("exercise_videos.id", ondelete="SET NULL"), nullable=True, index=True
    )
    protocol_template_id = Column(String(100), nullable=True)
    task_id = Column(
        Integer, ForeignKey("daily_tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # ===== EVENT DETAILS =====
    event_type = Column(String(50), nullable=False, index=True)
    # "flare_adverse", "fall", "cardiac", "infection", "hospitalization", "other"

    severity = Column(String(20), nullable=False, index=True)
    # "mild", "moderate", "severe", "life_threatening", "fatal"

    description = Column(Text, nullable=True)

    # ===== CLINICAL DETAILS =====
    symptoms = Column(JSON, nullable=True)
    # Example: ["severe_pain", "swelling", "fever"]

    onset_date = Column(DateTime(timezone=True), nullable=True)
    resolution_date = Column(DateTime(timezone=True), nullable=True)

    outcome = Column(String(50), nullable=True)
    # "resolved", "resolving", "ongoing", "sequelae", "fatal"

    action_taken = Column(String(100), nullable=True)
    # "plan_stopped", "plan_modified", "hospitalized", "er_visit", "none"

    # ===== CAUSALITY ASSESSMENT =====
    relatedness = Column(String(30), nullable=True)
    # "definitely_related", "probably_related", "possibly_related", "unlikely", "unrelated"

    contributing_factors = Column(JSON, nullable=True)
    # Example: ["medication_interaction", "patient_non_compliance", "protocol_error"]

    # ===== REPORTING =====
    reported_by_role = Column(String(30), nullable=True)
    # "patient", "caregiver", "doctor", "system_detected"

    reported_at = Column(DateTime(timezone=True), server_default=func.now())

    reviewed_by_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    review_notes = Column(EncryptedText, nullable=True)  # PHI: encrypted at rest

    # ===== STATUS =====
    status = Column(String(30), default="reported", index=True)
    # "reported", "under_review", "confirmed", "dismissed", "escalated"

    is_reportable = Column(Boolean, default=False)
    # True if must be reported to regulatory authorities

    regulatory_reported = Column(Boolean, default=False)
    regulatory_report_date = Column(DateTime(timezone=True), nullable=True)

    # ===== TIMESTAMPS =====
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<AdverseEvent(id={self.id}, code={self.event_code}, type={self.event_type}, severity={self.severity})>"
