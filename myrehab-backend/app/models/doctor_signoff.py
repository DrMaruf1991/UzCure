"""
Doctor Signoffs — v6.1 Table 21
Doctor review actions on generated plans: approve, reject, edit.
Tracks overrides with justification for audit trail.
"""

from sqlalchemy import Column, Integer, String, Text, DateTime, JSON, ARRAY, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.db.database import Base


class DoctorSignoff(Base):
    __tablename__ = "doctor_signoffs"

    id = Column(Integer, primary_key=True, index=True)
    plan_id = Column(
        UUID(as_uuid=True), ForeignKey("evidence_ledger.plan_id"), nullable=False, index=True
    )
    doctor_user_id = Column(Integer, nullable=False, index=True)
    action = Column(String(30), nullable=False)  # APPROVE, APPROVE_WITH_EDITS, REJECT, ACKNOWLEDGED
    edits_made = Column(JSON, nullable=True)
    edit_rationale = Column(Text, nullable=True)
    yellow_flags_reviewed = Column(ARRAY(String), nullable=True)
    override_rules = Column(ARRAY(String), nullable=True)
    override_justification = Column(Text, nullable=True)
    drug_alerts_reviewed = Column(ARRAY(String), nullable=True)
    drug_alert_actions = Column(JSON, nullable=True)
    plan_hash_at_signoff = Column(String(64), nullable=False)
    signed_at = Column(DateTime(timezone=True), server_default=func.now())
