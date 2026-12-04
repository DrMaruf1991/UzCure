"""
Plan Item Evidence — v6.1 Table 20
Per-exercise evidence trail linking each plan item to registry, guidelines, and fortress results.
v6.1: dose_envelope_from_registry comes from registry, NOT LLM output.
"""

from sqlalchemy import Column, Integer, String, Boolean, DateTime, JSON, ARRAY, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
import uuid
from app.db.database import Base


class PlanItemEvidence(Base):
    __tablename__ = "plan_item_evidence"

    id = Column(Integer, primary_key=True, index=True)
    plan_id = Column(
        UUID(as_uuid=True), ForeignKey("evidence_ledger.plan_id"), nullable=False, index=True
    )
    item_id = Column(UUID(as_uuid=True), nullable=False, default=uuid.uuid4)
    item_type = Column(String(20), nullable=False)  # exercise, education
    exercise_id = Column(String(100), nullable=True)
    laterality = Column(String(15), nullable=True)  # LEFT, RIGHT, BILATERAL
    pack_id = Column(String(50), nullable=True)
    chunk_ids = Column(ARRAY(String), nullable=True)
    evidence_tier = Column(Integer, nullable=False)
    safety_rules_applied = Column(ARRAY(String), nullable=True)
    drug_modifications_applied = Column(ARRAY(String), nullable=True)
    dose_assigned = Column(JSON, nullable=True)
    dose_envelope_from_registry = Column(JSON, nullable=True)  # v6.1: from registry, NOT LLM
    fortress_v2_registry = Column(Boolean, nullable=True)
    fortress_v3_dose = Column(Boolean, nullable=True)
    fortress_v4_contra = Column(Boolean, nullable=True)
    fortress_v5_drug = Column(Boolean, nullable=True)
    fortress_v7_evidence = Column(Boolean, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
