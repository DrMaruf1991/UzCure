"""
RehabProgress Model - Patient's Dynamic Plan State
==================================================
Tracks the patient's current position in their rehab plan.
Separates MUTABLE progress from IMMUTABLE plan blueprint.

This model changes daily. The RehabPlan does NOT change after approval.
"""

from datetime import date, datetime, timezone
from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Boolean, Date, Float, Numeric
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.db.database import Base


class RehabProgress(Base):
    __tablename__ = "rehab_progress"
    __table_args__ = {"extend_existing": True}

    id = Column(Integer, primary_key=True, index=True)
    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): clinic_id
    # for direct clinic-scoped filtering. nullable=True to match the migration
    # (NOT NULL deferred until backfill). Added so the ORM model the test harness
    # builds via create_all matches the real (migration-built) schema.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # ===== LINKS =====
    patient_id = Column(
        Integer,
        ForeignKey("patients.id", ondelete="SET NULL"),
        nullable=False,
        unique=True,
        index=True,
    )
    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # ===== CURRENT POSITION =====
    current_day = Column(Integer, default=1, nullable=False)  # Day 1, 2, 3... of plan
    current_phase = Column(Integer, default=1, nullable=False)  # Phase 1, 2, 3...
    plan_start_date = Column(Date, nullable=True)  # When patient started this plan
    last_completed_date = Column(Date, nullable=True)  # Last day fully completed

    # ===== PLAN STATE =====
    is_paused = Column(Boolean, default=False, index=True)
    paused_at = Column(DateTime(timezone=True), nullable=True)
    pause_reason = Column(String(200), nullable=True)
    paused_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)  # Doctor/system

    # ===== REGRESSION TRACKING =====
    regression_level = Column(Integer, default=0)  # 0=none, 1=mild, 2=moderate, 3=severe
    regression_reason = Column(String(300), nullable=True)
    regression_triggered_at = Column(DateTime(timezone=True), nullable=True)
    dose_modifier = Column(Numeric(4, 3), default=1.0)  # 1.0=normal, 0.5=50% reduction, etc.

    # ===== ADHERENCE METRICS =====
    total_days_completed = Column(Integer, default=0)
    total_days_missed = Column(Integer, default=0)
    current_streak = Column(Integer, default=0)  # Consecutive days completed
    longest_streak = Column(Integer, default=0)
    overall_adherence_percent = Column(Numeric(5, 2), nullable=True)

    # ===== PAIN/SYMPTOM AVERAGES =====
    avg_pain_last_7_days = Column(Float, nullable=True)
    avg_fatigue_last_7_days = Column(Float, nullable=True)
    warning_flares_count = Column(Integer, default=0)
    adverse_flares_count = Column(Integer, default=0)

    # ===== NEXT ACTIONS =====
    next_review_date = Column(Date, nullable=True)  # Doctor review checkpoint
    next_phase_date = Column(Date, nullable=True)  # Expected phase transition

    # ===== TIMESTAMPS =====
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # ===== RELATIONSHIPS =====
    patient = relationship("Patient", backref="rehab_progress")
    plan = relationship("RehabPlan", backref="progress_records")

    def advance_day(self) -> bool:
        """Advance to next day if not paused."""
        if self.is_paused:
            return False
        self.current_day += 1
        self.total_days_completed += 1
        self.current_streak += 1
        if self.current_streak > self.longest_streak:
            self.longest_streak = self.current_streak
        self.last_completed_date = date.today()
        return True

    def pause(self, reason: str, paused_by_id: int = None):
        """Pause the plan (doctor or system triggered)."""
        self.is_paused = True
        self.paused_at = datetime.now(timezone.utc)
        self.pause_reason = reason
        self.paused_by_id = paused_by_id

    def resume(self):
        """Resume a paused plan."""
        self.is_paused = False
        self.paused_at = None
        self.pause_reason = None
        self.paused_by_id = None

    def apply_regression(self, level: int, reason: str):
        """Apply regression (reduce intensity)."""
        self.regression_level = level
        self.regression_reason = reason
        self.regression_triggered_at = datetime.now(timezone.utc)
        # Adjust dose modifier based on regression level
        dose_modifiers = {0: 1.0, 1: 0.75, 2: 0.5, 3: 0.25}
        self.dose_modifier = dose_modifiers.get(level, 0.5)

    def clear_regression(self):
        """Clear regression after recovery."""
        self.regression_level = 0
        self.regression_reason = None
        self.regression_triggered_at = None
        self.dose_modifier = 1.0

    def miss_day(self):
        """Record a missed day."""
        self.total_days_missed += 1
        self.current_streak = 0

    def __repr__(self):
        return f"<RehabProgress(patient={self.patient_id}, day={self.current_day}, paused={self.is_paused})>"
