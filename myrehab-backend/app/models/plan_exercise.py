from sqlalchemy.orm import validates

"""
PlanExercise Model (Enhanced with Video Binding)
================================================
Structured exercises within a rehab plan.
Each exercise has frequency, sets, reps, schedule, and video reference.
"""

from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Boolean, Text, JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.db.database import Base


class PlanExercise(Base):
    __tablename__ = "plan_exercises"

    id = Column(Integer, primary_key=True, index=True)

    # ===== LINK TO PLAN =====
    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): the table
    # carries its own clinic_id for direct clinic-scoped filtering. nullable=True
    # to match the migration (NOT NULL deferred until backfill completes). Without
    # this column the ORM model the test harness builds via create_all diverges
    # from the real (migration-built) schema and approval writes fail.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # Which rehab phase this exercise belongs to. Present in the table since it
    # was created (migration v051_video_and_plan_link, server_default='1') and
    # written by the approval path, but the ORM model historically omitted it —
    # causing the create_all-built test schema to diverge from production.
    phase_number = Column(Integer, server_default="1")

    # ===== EXERCISE DETAILS =====
    exercise_name = Column(Text, nullable=False)

    # Canonical exercise ID from registry (PRIMARY identifier)
    # Example: NEURO_BRAIN_UL_REACH_SIT_001
    exercise_id = Column(String(100), nullable=False, index=True)

    @validates("exercise_id")
    def validate_exercise_id_format(self, key, value):
        """
        Application-level validation for exercise_id (B09 fix).
        DB FK not practical since exercises live in Python registries.
        """
        if value is None:
            raise ValueError("exercise_id cannot be None")
        if not isinstance(value, str) or len(value) < 3:
            raise ValueError(f"Invalid exercise_id format: {value!r}")
        import re

        if not re.match(r"^[a-z]{2,}_(([a-z]+_)*[a-z]+_)?\d{3,}$", value):
            import logging

            logging.getLogger(__name__).warning(
                "[PlanExercise] exercise_id '%s' doesn't match registry format "
                "(expected: specialty_category_NNN)",
                value,
            )
        return value

    exercise_description = Column(Text, nullable=True)
    target_area = Column(String(100), nullable=True)

    # ===== VIDEO BINDING (NEW) =====
    video_url = Column(Text, nullable=True)
    thumbnail_url = Column(Text, nullable=True)
    video_source = Column(String(200), nullable=True)  # e.g., "PhysioTools", "HEP2Go", "Custom"
    video_evidence_level = Column(Text, nullable=True)  # e.g., "A", "B", "C"
    exercise_video_id = Column(Integer, ForeignKey("exercise_videos.id"), nullable=True)

    # ===== CONDITION & EVIDENCE (v2.0 - Extended Registry) =====
    applicable_conditions = Column(
        JSONB().with_variant(JSON(), "sqlite"), nullable=True
    )  # ["stroke_ischemic", "parkinson"]
    evidence_source = Column(Text, nullable=True)  # "MDS 2018, AHA/ASA 2016"
    evidence_level = Column(Text, nullable=True)  # A, B, C, D
    safety_level = Column(String(20), nullable=True)  # very_low, low, moderate, high
    body_system = Column(String(50), nullable=True)  # NEURO_BRAIN, NEURO_SPINE, etc.
    body_region = Column(String(50), nullable=True)  # UL, LL, TRUNK, GAIT, etc.

    # ===== PRESCRIPTION =====
    # NO MODEL DEFAULT DOSE (O3, 2026-10-09). `default=3` / `default=10` /
    # `default="daily"` also fired for an explicit None, so any ORM writer that
    # carried an unset dose (a version copy, an MDT amendment) stored "3 x 10,
    # daily" that no clinician prescribed. An unset dose is NULL.
    sets = Column(Integer, nullable=True)
    reps = Column(Integer, nullable=True)
    hold_seconds = Column(Integer, nullable=True)
    duration_minutes = Column(Integer, nullable=True)

    # ===== SCHEDULE =====
    # `frequency` is a localized display label (uz/ru/en free text) and must NOT
    # be the source of scheduling truth — the scheduler could not parse it across
    # languages and silently ran weekly-dosed exercises every day. `days_per_week`
    # (1–7; 7 = daily) is the structured, language-independent scheduling truth the
    # task compiler reads. Nullable so legacy rows (pre-migration) fall back to the
    # deterministic multilingual frequency parser in TaskSchedulerService.
    frequency = Column(Text, nullable=True)
    days_per_week = Column(Integer, nullable=True)

    # ===== SAFETY THRESHOLDS (NEW) =====
    stop_if_pain_exceeds = Column(Integer, nullable=True)
    precautions = Column(Text, nullable=True)
    contraindications = Column(Text, nullable=True)

    # ===== ORDER & STATUS =====
    sort_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)

    # ===== ADAPTIVE LOAD (v0.7.0) =====
    auto_adjust_enabled = Column(Boolean, default=False)
    min_sets = Column(Integer, nullable=True)
    max_sets = Column(Integer, nullable=True)

    # ===== TIMESTAMPS =====
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def has_video(self) -> bool:
        """Check if exercise has an associated video."""
        return bool(self.video_url)

    def to_daily_task_snapshot(self) -> dict:
        """
        Create a snapshot dict for DailyTask creation.
        This ensures task has all info even if plan changes later.
        """
        return {
            "exercise_name": self.exercise_name,
            "exercise_description": self.exercise_description,
            "prescribed_sets": self.sets,
            "prescribed_reps": self.reps,
            "prescribed_hold_seconds": self.hold_seconds,
            "prescribed_duration_minutes": self.duration_minutes,
            "exercise_video_url": self.video_url,
            "exercise_thumbnail_url": self.thumbnail_url,
            "video_source": self.video_source,
            "video_evidence_level": self.video_evidence_level,
            "stop_if_pain_exceeds": self.stop_if_pain_exceeds,
            "precautions": self.precautions,
            "contraindications": self.contraindications,
        }

    def __repr__(self):
        return f"<PlanExercise(id={self.id}, name={self.exercise_name}, plan_id={self.plan_id}, has_video={self.has_video()})>"
