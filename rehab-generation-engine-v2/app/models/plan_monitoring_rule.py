"""Executable, plan-version-scoped monitoring prescriptions (RETIRED 2026-10-01).

The home-monitoring section was removed from the plan by owner decision: no
code path writes or reads this table any more. The model and the table stay
because the mobile deployment shares the database and no migration is part of
the removal; the RLS registry keeps its tenant policy (app/db/rls.py).
"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.sql import func

from app.db.database import Base


class PlanMonitoringRule(Base):
    __tablename__ = "plan_monitoring_rules"
    __table_args__ = (UniqueConstraint("plan_id", "dedupe_key", name="uq_plan_monitoring_rule"),)

    id = Column(Integer, primary_key=True)
    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dedupe_key = Column(String(300), nullable=False)
    parameter = Column(String(200), nullable=False)
    label = Column(String(300), nullable=False)
    indication = Column(Text, nullable=False)
    unit = Column(String(100), nullable=False)
    cadence = Column(String(300), nullable=False)
    min_value = Column(Float, nullable=True)
    max_value = Column(Float, nullable=True)
    trend_window = Column(Integer, nullable=False)
    trend_direction = Column(String(20), nullable=False)
    patient_action = Column(Text, nullable=False)
    clinician_consequence = Column(Text, nullable=False)
    evidence_ids = Column(JSON, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
