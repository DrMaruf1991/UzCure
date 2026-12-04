"""HIGH-13: Exercise monitoring session results - persisted to DB."""

from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, Numeric
from datetime import datetime, timezone
from app.db.database import Base


class ExerciseSessionResult(Base):
    __tablename__ = "exercise_session_results"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # Nullable only for pre-v1065 legacy rows. All new API writes populate the
    # complete prescription provenance.
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    plan_exercise_id = Column(
        Integer, ForeignKey("plan_exercises.id", ondelete="SET NULL"), nullable=True, index=True
    )
    exercise_type = Column(String(100), nullable=False, index=True)
    reps_completed = Column(Integer, default=0)
    sets_completed = Column(Integer, default=0)
    hold_time_seconds = Column(Numeric(7, 2), default=0)
    avg_form_score = Column(Numeric(5, 2), default=0)
    max_rom_achieved = Column(Numeric(5, 2), default=0)
    form_errors = Column(Text, nullable=True)
    pain_reported = Column(Integer, default=0)
    session_duration_seconds = Column(Numeric(7, 2), default=0)
    feedback_grade = Column(String(20), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
