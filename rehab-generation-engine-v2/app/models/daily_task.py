"""
DailyTask Model (Enhanced with Video Binding & Safety)
======================================================
Daily tasks generated from plan exercises.
Each task represents one exercise to do on a specific date.
Includes:
- Video URL snapshot for patient display
- Pain threshold enforcement
- Red flag tracking
"""

from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Boolean, Text, Date, Index

from app.core.encryption import EncryptedText
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.sql import func

from app.db.database import Base


class DailyTask(Base):
    __tablename__ = "daily_tasks"

    # MEDIUM-01 FIX: Composite index for common query pattern
    __table_args__ = (
        Index("ix_daily_tasks_patient_date", "patient_id", "scheduled_date"),
        Index("ix_daily_tasks_patient_date_status", "patient_id", "scheduled_date", "status"),
        Index(
            "ix_daily_tasks_patient_plan_date_status",
            "patient_id",
            "plan_id",
            "scheduled_date",
            "status",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    # ===== LINKS =====
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    plan_exercise_id = Column(
        Integer, ForeignKey("plan_exercises.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # ===== TASK DATE =====
    scheduled_date = Column(Date, nullable=False, index=True)

    # ===== EXERCISE SNAPSHOT =====
    exercise_name = Column(Text, nullable=False)
    exercise_description = Column(Text, nullable=True)
    # NO DEFAULT DOSE.
    #
    # These carried `default=3` and `default=10`, so a writer that deliberately
    # passed None -- because the exercise is prescribed by DURATION and has no
    # sets or reps -- had "3 x 10" written underneath it by the ORM. The
    # v2 delivery path stores NULL correctly via raw SQL and was unaffected;
    # every ORM writer was not.
    #
    # A missing dose must stay missing so the surface that renders it can say
    # so, rather than showing the patient a prescription nobody wrote.
    prescribed_sets = Column(Integer, nullable=True)
    prescribed_reps = Column(Integer, nullable=True)
    prescribed_hold_seconds = Column(Integer, nullable=True)
    prescribed_duration_minutes = Column(Integer, nullable=True)

    # ===== VIDEO BINDING (NEW) =====
    exercise_video_url = Column(Text, nullable=True)
    exercise_thumbnail_url = Column(Text, nullable=True)
    video_source = Column(String(200), nullable=True)  # e.g., "PhysioTools", "HEP2Go"
    video_evidence_level = Column(String(20), nullable=True)  # e.g., "A", "B", "C"

    # ===== SAFETY THRESHOLDS (NEW) =====
    stop_if_pain_exceeds = Column(Integer, nullable=True)  # patient-plan threshold only
    precautions = Column(Text, nullable=True)  # Safety warnings for patient
    contraindications = Column(Text, nullable=True)  # When NOT to do exercise

    # ===== COMPLETION TRACKING =====
    status = Column(String(20), default="pending", index=True)
    completed_sets = Column(Integer, nullable=True)
    completed_reps = Column(Integer, nullable=True)
    completed_duration_minutes = Column(Integer, nullable=True)

    # ===== PATIENT FEEDBACK =====
    pain_level_before = Column(Integer, nullable=True)
    pain_level_after = Column(Integer, nullable=True)
    difficulty_rating = Column(Integer, nullable=True)
    patient_notes = Column(EncryptedText, nullable=True)  # PHI: encrypted at rest

    # ===== RED FLAG TRACKING (NEW) =====
    red_flag_triggered = Column(Boolean, default=False, index=True)
    red_flag_reason = Column(String(300), nullable=True)
    red_flag_acknowledged = Column(Boolean, default=False)
    red_flag_acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    clinician_reviewed_at = Column(DateTime(timezone=True), nullable=True, index=True)
    clinician_reviewed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    clinician_review_disposition = Column(String(40), nullable=True)

    # ===== TIMESTAMPS =====
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    # Present in the table since creation (v051/v101) and re-affirmed by the
    # v813 daily_tasks schema guard; written by the deliver path. The ORM model
    # historically omitted it, so the create_all-built test schema lacked it.
    updated_at = Column(DateTime(timezone=True), server_default=func.now())
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # ===== ADAPTIVE LOAD (v0.7.0) =====
    ai_adjusted = Column(Boolean, default=False)
    adjustment_reason = Column(String(200), nullable=True)
    original_sets = Column(Integer, nullable=True)
    original_reps = Column(Integer, nullable=True)

    # ===== OFFLINE MODE (v0.7.0) =====
    offline_completed = Column(Boolean, default=False)
    offline_sync_id = Column(String(100), nullable=True)
    synced_at = Column(DateTime(timezone=True), nullable=True)

    # ===== CAREGIVER ASSISTANCE TRACKING (v0.8.0) =====
    logged_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    assistance_level = Column(
        String(20), nullable=True
    )  # independent, minimal, moderate, maximal, dependent
    assisted_by_caregiver_link_id = Column(Integer, ForeignKey("caregiver_links.id"), nullable=True)
    assistance_notes = Column(Text, nullable=True)
    caregiver_logged_at = Column(DateTime(timezone=True), nullable=True)

    def check_red_flags(self) -> tuple:
        """Flag the task when reported pain exceeds the patient's OWN plan
        threshold.

        MANDATE: no hardcoded clinical cut-offs. `stop_if_pain_exceeds` is the
        patient-specific bar the LLM/clinician set for THIS exercise (carried
        from the plan → task). The old generic heuristics (a fixed +3 pain-delta
        and a difficulty≥4/pain≥6 rule) were hardcoded clinical knowledge and are
        removed; the plan's per-exercise threshold is the single source of truth.

        Returns: (is_flagged: bool, reason: str or None)
        """
        if (
            self.pain_level_after is not None
            and self.stop_if_pain_exceeds is not None
            and self.pain_level_after > self.stop_if_pain_exceeds
        ):
            return True, (
                f"Pain level ({self.pain_level_after}/10) exceeds this exercise's "
                f"plan threshold ({self.stop_if_pain_exceeds}/10)"
            )
        return False, None

    def complete_with_feedback(
        self,
        completed_sets: int,
        completed_reps: int,
        pain_before: int,
        pain_after: int,
        difficulty: int,
        notes: str = None,
    ) -> bool:
        """
        Complete task with feedback and automatic red flag checking.
        Returns False if red flag was triggered.
        """
        self.completed_sets = completed_sets
        self.completed_reps = completed_reps
        self.pain_level_before = pain_before
        self.pain_level_after = pain_after
        self.difficulty_rating = difficulty
        self.patient_notes = notes
        self.completed_at = datetime.now(timezone.utc)

        # Check for red flags
        is_flagged, reason = self.check_red_flags()
        if is_flagged:
            self.red_flag_triggered = True
            self.red_flag_reason = reason
            self.status = "flagged"
            return False

        self.status = "completed"
        return True

    @hybrid_property
    def is_completed(self):
        """Completion is tracked via `status`; expose it as is_completed so both
        instance access (t.is_completed) and query filters (DailyTask.is_completed
        == True) work. There is no separate is_completed column."""
        return self.status == "completed"

    @is_completed.expression
    def is_completed(cls):
        return cls.status == "completed"

    def has_video(self) -> bool:
        """Check if task has an associated video."""
        return bool(self.exercise_video_url)

    def __repr__(self):
        return f"<DailyTask(id={self.id}, patient={self.patient_id}, exercise={self.exercise_name}, date={self.scheduled_date}, status={self.status})>"
