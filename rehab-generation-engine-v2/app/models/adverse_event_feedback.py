"""
Adverse Event Feedback — v6.1 Table 26
Exercise-specific adverse events fed back to registry for quality improvement.
Different from existing AdverseEvent model — this links to evidence_ledger + exercise_registry.
"""

from sqlalchemy import Column, Integer, String, Text, Boolean, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.db.database import Base


class AdverseEventFeedback(Base):
    __tablename__ = "adverse_event_feedback"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, nullable=False, index=True)
    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): clinic_id
    # for direct clinic-scoped filtering. nullable=True to match the migration
    # (NOT NULL deferred until backfill). Added so the ORM model the test harness
    # builds via create_all matches the real (migration-built) schema.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )
    plan_id = Column(
        UUID(as_uuid=True), ForeignKey("evidence_ledger.plan_id"), nullable=True, index=True
    )
    exercise_id = Column(String(100), nullable=True, index=True)
    event_type = Column(
        String(30), nullable=False
    )  # pain_increase, swelling, dizziness, fall, other
    severity = Column(String(20), nullable=False)  # MILD, MODERATE, SEVERE
    description = Column(Text, nullable=True)
    reported_at = Column(DateTime(timezone=True), server_default=func.now())
    doctor_notified = Column(Boolean, default=False)
    resolution = Column(Text, nullable=True)
    fed_back_to_registry = Column(Boolean, default=False)
