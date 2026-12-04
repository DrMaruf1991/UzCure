"""
Patient Goals — v6.1 Table 25
Patient-stated functional goals aligned to plan generation.
v6.1 fix: was missing from PlanObject, now included.
"""

from sqlalchemy import Column, Integer, String, Text, Boolean, Date, DateTime, JSON
from sqlalchemy.sql import func
from app.db.database import Base


class PatientGoal(Base):
    __tablename__ = "patient_goals"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, nullable=False, index=True)
    goal_text_en = Column(Text, nullable=False)
    goal_text_original = Column(Text, nullable=True)
    goal_type = Column(
        String(30), nullable=True
    )  # mobility, strength, independence, pain_reduction
    target_date = Column(Date, nullable=True)
    functional_benchmark = Column(
        JSON, nullable=True
    )  # {"metric": "walk_distance_m", "target": 500}
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
