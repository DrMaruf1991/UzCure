# STATUS: ORPHAN — has migration (task_schedules table), scheduling planned v7.0.
# Wire into endpoints or remove in future cleanup.
"""
Task Schedule Model
===================
Scheduling system for patient exercises.
Created: v0.7.0
"""

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean, Time
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.sql import func
from app.db.database import Base


class TaskSchedule(Base):
    """Schedule configuration for patient exercises."""

    __tablename__ = "task_schedules"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=False, index=True
    )
    plan_id = Column(Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=False)
    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): clinic_id
    # for direct clinic-scoped filtering. nullable=True to match the migration
    # (NOT NULL deferred until backfill). Added so the ORM model the test harness
    # builds via create_all matches the real (migration-built) schema.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )
    plan_exercise_id = Column(
        Integer, ForeignKey("plan_exercises.id", ondelete="SET NULL"), nullable=True
    )

    schedule_type = Column(String(20), default="daily")  # daily, alternate_days, custom
    days_of_week = Column(JSON, nullable=True)  # [0,1,2,3,4,5,6] for custom
    preferred_time = Column(Time, nullable=True)
    frequency_per_day = Column(Integer, default=1)

    auto_adjust_enabled = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
