"""
AdvisoryTemplate — Templates for Module B (Advisory & Specialist Routing).
Used for ESCALATE, HALT, SPECIALIST_REQUIRED, NOT_APPLICABLE, MONITORING_ONLY.
Fix 8 of 25.
"""

from sqlalchemy import Column, Integer, String, JSON, Boolean, DateTime, func
from app.db.database import Base


class AdvisoryTemplate(Base):
    __tablename__ = "advisory_templates"

    id = Column(Integer, primary_key=True, index=True)
    advisory_type = Column(
        String(50),
        nullable=False,
        index=True,
        comment="emergency | specialist_referral | not_applicable | monitoring_only",
    )
    condition_pattern = Column(
        JSON, nullable=True, default=list, comment="ICD/keyword patterns that match this template"
    )
    template_en = Column(String(2000), nullable=False)
    template_ru = Column(String(2000), nullable=False)
    template_uz = Column(String(2000), nullable=False)
    specialist_type = Column(String(100), nullable=True)
    assessments = Column(
        JSON, nullable=True, default=list, comment="Required assessments before rehab"
    )
    reassessment_criteria_en = Column(String(1000), nullable=True)
    reassessment_criteria_ru = Column(String(1000), nullable=True)
    reassessment_criteria_uz = Column(String(1000), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
