# STATUS: ORPHAN — has migration (patient_analytics_daily), analytics dashboard planned v7.0.
# Wire into endpoints or remove in future cleanup.
"""
Patient Analytics Daily Model
=============================
Daily aggregated analytics for patient progress tracking.
Created: v0.7.0
"""

from sqlalchemy import Column, Integer, Date, DateTime, ForeignKey, Numeric
from sqlalchemy.sql import func
from app.db.database import Base


class PatientAnalyticsDaily(Base):
    """Daily aggregated statistics for a patient."""

    __tablename__ = "patient_analytics_daily"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=False, index=True
    )
    date = Column(Date, nullable=False, index=True)

    # Task metrics
    tasks_assigned = Column(Integer, default=0)
    tasks_completed = Column(Integer, default=0)
    completion_rate = Column(Numeric(5, 2), nullable=True)

    # Health metrics
    pain_score_avg = Column(Numeric(3, 1), nullable=True)

    # Activity metrics
    total_exercise_minutes = Column(Integer, default=0)
    points_earned = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        # Unique constraint on patient_id + date
        {"sqlite_autoincrement": True},
    )
