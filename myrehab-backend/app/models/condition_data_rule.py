"""
ConditionDataRule — DB-backed data sufficiency rules per condition.
Replaces _CONDITION_DATA_RULES hardcoded dict in data_sufficiency/engine.py.
Fix 12 of 25.
"""

from sqlalchemy import Column, Integer, String, Boolean, DateTime, func
from app.db.database import Base


class ConditionDataRule(Base):
    __tablename__ = "condition_data_rules"

    id = Column(Integer, primary_key=True, index=True)
    condition_key = Column(
        String(50), nullable=False, index=True, comment="e.g. ckd, diabetes, cardiac, hypertension"
    )
    field_path = Column(
        String(100), nullable=False, comment="e.g. labs.creatinine, vitals.bp_systolic"
    )
    display_name = Column(String(100), nullable=False)
    priority = Column(
        String(20), nullable=False, default="IMPORTANT", comment="CRITICAL | IMPORTANT | OPTIONAL"
    )
    clinical_rationale = Column(String(500), nullable=False)
    doctor_action_en = Column(String(300), nullable=False)
    doctor_action_ru = Column(String(300), nullable=False)
    doctor_action_uz = Column(String(300), nullable=False)
    guideline_source = Column(String(200), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
