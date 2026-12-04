"""
Plan Expiration — v6.1 Table 31
Tracks plan validity period and triggers follow-up scheduling.
"""

from sqlalchemy import Column, Integer, Boolean, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from app.db.database import Base


class PlanExpiration(Base):
    __tablename__ = "plan_expiration"

    id = Column(Integer, primary_key=True, index=True)
    plan_id = Column(
        UUID(as_uuid=True), ForeignKey("evidence_ledger.plan_id"), nullable=False, index=True
    )
    patient_id = Column(Integer, nullable=False, index=True)
    phase_duration_days = Column(Integer, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    reminder_sent_at = Column(DateTime(timezone=True), nullable=True)
    expired_notification_sent = Column(Boolean, default=False)
    followup_scheduled = Column(Boolean, default=False)
