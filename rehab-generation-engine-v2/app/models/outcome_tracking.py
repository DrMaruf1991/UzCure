"""
Outcome Tracking Model
======================
Track patient progress with standardized clinical measures.
Created: v0.5.3
"""

from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.database import Base


class OutcomeAssessment(Base):
    """Standardized outcome assessments for tracking progress."""

    __tablename__ = "outcome_assessments"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id = Column(Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True, index=True)
    assessed_by = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    # Assessment type
    assessment_type = Column(
        String(50), nullable=False
    )  # pain, rom, strength, function, quality_of_life
    assessment_tool = Column(
        String(100), nullable=True
    )  # VAS, NPRS, Goniometer, MMT, KOOS, SF-36, etc.

    # Scores
    score_value = Column(Float, nullable=False)
    score_max = Column(Float, nullable=True)  # Maximum possible score
    score_unit = Column(String(20), nullable=True)  # degrees, kg, %, points

    # Location/context
    body_region = Column(String(50), nullable=True)  # knee, shoulder, back, etc.
    side = Column(String(10), nullable=True)  # left, right, bilateral

    # Clinical notes
    notes = Column(Text, nullable=True)

    # Timestamps
    assessed_at = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    patient = relationship("Patient")


class ComplianceLog(Base):
    """Track patient exercise compliance."""

    __tablename__ = "compliance_logs"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id = Column(Integer, ForeignKey("daily_tasks.id"), nullable=True, index=True)
    plan_id = Column(Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True, index=True)

    # What was supposed to happen
    scheduled_date = Column(DateTime(timezone=True), nullable=False)
    exercise_name = Column(String(200), nullable=True)
    prescribed_sets = Column(Integer, nullable=True)
    prescribed_reps = Column(Integer, nullable=True)

    # What actually happened
    completed = Column(Boolean, default=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    actual_sets = Column(Integer, nullable=True)
    actual_reps = Column(Integer, nullable=True)

    # Patient feedback
    pain_before = Column(Integer, nullable=True)  # 0-10
    pain_after = Column(Integer, nullable=True)  # 0-10
    difficulty_rating = Column(Integer, nullable=True)  # 1-5
    patient_notes = Column(Text, nullable=True)

    # Video watched?
    video_watched = Column(Boolean, default=False)
    video_watch_duration = Column(Integer, nullable=True)  # seconds

    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ProgressSnapshot(Base):
    """Weekly/periodic progress snapshots for trend analysis."""

    __tablename__ = "progress_snapshots"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id = Column(Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True, index=True)

    # Time period
    week_number = Column(Integer, nullable=False)
    phase_number = Column(Integer, nullable=True)
    snapshot_date = Column(DateTime(timezone=True), server_default=func.now())

    # Compliance metrics
    exercises_prescribed = Column(Integer, default=0)
    exercises_completed = Column(Integer, default=0)
    # No default: a Python-side `default=0.0` is applied by SQLAlchemy whenever
    # the value is None at INSERT, so it silently overwrote "nothing was
    # scheduled, so adherence is unmeasured" with a durable 0%. The counts
    # above keep their defaults -- zero prescribed really is zero prescribed --
    # but a RATE with no denominator is absent, not zero.
    compliance_rate = Column(Float, nullable=True)  # 0-100%, or NULL when unmeasured

    # Pain trends
    avg_pain_score = Column(Float, nullable=True)
    max_pain_score = Column(Float, nullable=True)
    pain_trend = Column(String(20), nullable=True)  # improving, stable, worsening

    # Functional scores (if assessed)
    functional_score = Column(Float, nullable=True)
    functional_tool = Column(String(50), nullable=True)

    # Doctor assessment
    doctor_rating = Column(String(20), nullable=True)  # on_track, ahead, behind, concern
    doctor_notes = Column(Text, nullable=True)

    # Auto-generated insights
    ai_insights = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
