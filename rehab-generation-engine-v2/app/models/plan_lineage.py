"""
Plan Lineage — v6.1 Table 22
Tracks plan-to-plan evolution per patient: phase changes, drug updates, improvements.
"""

from sqlalchemy import Column, Integer, String, DateTime, JSON, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.db.database import Base


class PlanLineage(Base):
    __tablename__ = "plan_lineage"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, nullable=False, index=True)
    plan_id = Column(UUID(as_uuid=True), ForeignKey("evidence_ledger.plan_id"), nullable=False)
    sequence_number = Column(Integer, nullable=False)
    phase_at_generation = Column(String(30), nullable=True)
    previous_plan_id = Column(UUID(as_uuid=True), nullable=True)
    reason = Column(
        String(30), nullable=False
    )  # initial, phase_advance, med_change, regression, manual
    improvements_from_previous = Column(JSON, nullable=True)
    drug_changes_from_previous = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("patient_id", "sequence_number", name="uq_patient_plan_seq"),
    )
