"""
Exercise Condition Lookup Model
===============================
Links exercises to applicable conditions for efficient queries.
Part of Extended Registry (1441 exercises across 14 specialties).

Created: January 2026
"""

from sqlalchemy import Column, Integer, String, Boolean, Text, DateTime, UniqueConstraint
from sqlalchemy.sql import func

from app.db.database import Base


class ExerciseCondition(Base):
    """
    Lookup table linking exercise_ids to conditions.
    Enables efficient queries like: "Get all exercises for Parkinson's"
    """

    __tablename__ = "exercise_conditions"

    id = Column(Integer, primary_key=True, index=True)

    # Canonical exercise ID from registry (e.g., PD_LSVT_BIG_001)
    exercise_id = Column(String(100), nullable=False, index=True)

    # Condition code (e.g., stroke_ischemic, parkinson, multiple_sclerosis)
    condition_code = Column(String(100), nullable=False, index=True)

    # Human-readable condition name
    condition_name = Column(String(200), nullable=True)

    # True if this is a primary indication for the exercise
    is_primary = Column(Boolean, default=False)

    # Evidence level for this specific condition (may differ from general)
    evidence_level = Column(String(10), nullable=True)

    # Condition-specific precautions
    precautions = Column(Text, nullable=True)

    # True if exercise is contraindicated for this condition
    contraindicated = Column(Boolean, default=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("exercise_id", "condition_code", name="uq_exercise_condition"),
    )

    def __repr__(self):
        return f"<ExerciseCondition(exercise={self.exercise_id}, condition={self.condition_code})>"


# ConditionPrecaution (condition_precautions) was removed by v1172 (E5-10): a
# seeded per-condition precaution table is a hardcoded clinical rule store.
