"""
Task Service
============
Business logic for daily tasks:
- Generate tasks from plan exercises
- Get today's tasks for a patient
- Complete/skip tasks
- Calculate progress
"""

import logging
from dataclasses import dataclass
from datetime import datetime, date, timezone
from app.core.clinic_time import clinic_today
from typing import List, Optional
from sqlalchemy.orm import Session

from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.daily_task import DailyTask
from app.services.safety_monitor import get_safety_monitor

logger = logging.getLogger(__name__)


class TaskExecutionBlocked(ValueError):
    """The task exists but the approved plan does not currently permit execution."""


class TaskSafetyEvaluationFailed(RuntimeError):
    """Completion could not be committed because safety evaluation failed."""


@dataclass(frozen=True)
class CaregiverCompletionContext:
    """Verified caregiver attribution applied atomically with task completion."""

    user_id: int
    caregiver_link_id: int
    assistance_level: str
    assistance_notes: Optional[str] = None


@dataclass(frozen=True)
class OfflineCompletionContext:
    """Patient-reported offline occurrence with explicit sync provenance."""

    sync_id: str
    observed_at: datetime


def _require_task_execution_allowed(
    db: Session, task_id: int, patient_id: int
) -> Optional[DailyTask]:
    """Return an owned task only when today's active plan permits execution.

    This is the canonical mutation guard. Patient UI visibility, direct API
    calls, and retry paths must not disagree about future dates, pause state,
    plan lifecycle, or patient-specific safety holds.
    """
    task = (
        db.query(DailyTask)
        .filter(DailyTask.id == task_id, DailyTask.patient_id == patient_id)
        .first()
    )
    if not task:
        return None
    if task.scheduled_date != clinic_today():
        raise TaskExecutionBlocked("Only a task scheduled for today can be executed.")

    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.id == task.plan_id,
            RehabPlan.patient_id == patient_id,
            RehabPlan.clinic_id == task.clinic_id,
        )
        .first()
    )
    # DELIVERED is executable. The v2 pipeline ends there and never transitions
    # to ACTIVE, so `status != "active"` refused every Start and Done on a plan
    # the patient could see listed in front of them -- `plan_slicer` renders
    # `active|paused|delivered`. Visible but not executable is the worst
    # possible state: the patient believes the app is broken and the doctor sees
    # perfect non-adherence.
    from app.domain.plan.lifecycle import is_executable

    if not plan or not is_executable(plan.status) or bool(plan.is_paused):
        raise TaskExecutionBlocked("The rehabilitation plan is not active for execution.")

    from app.services.plan_slicer import PlanSlicer

    hold = PlanSlicer(db).get_execution_hold(patient_id, plan)
    if hold.get("hold"):
        raise TaskExecutionBlocked(
            hold.get("reason") or "The care team must review a safety hold before execution."
        )
    return task


# ==============================================================================
# HELPER FUNCTIONS
# ==============================================================================


def get_day_abbreviation(d: date) -> str:
    """Convert date to day abbreviation (mon, tue, wed, thu, fri, sat, sun)."""
    days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    return days[d.weekday()]


def should_exercise_run_on_date(
    frequency: str, target_date: date, days_per_week: object = None
) -> bool:
    """Check if an exercise runs on a given date.

    Scheduling truth is the structured `days_per_week` (1-7); the free-text
    `frequency` label is a deterministic multilingual fallback (uz/ru/en). This
    replaces the old English-only comma/keyword parser that silently DROPPED any
    localized weekly label (day-abbr never matched -> exercise never ran).
    Explicit comma-separated day lists (e.g. "mon,wed,fri") are still honored.
    """
    from app.services.exercise_schedule import (
        clamp_days_per_week,
        parse_days_per_week,
        weekdays_for_days_per_week,
    )

    f = (frequency or "").lower().strip()

    # Explicit weekday list (legacy format) — honor it directly.
    if "," in f:
        day_abbr = get_day_abbreviation(target_date)
        return day_abbr in [d.strip() for d in f.split(",")]
    if f == "weekends":
        return target_date.weekday() >= 5

    dpw = clamp_days_per_week(days_per_week)
    if dpw is None:
        dpw = parse_days_per_week(f)
    if dpw is None:
        dpw = 7  # unresolved -> daily (do not leave the patient with no tasks)
    return target_date.weekday() in weekdays_for_days_per_week(dpw)


# ==============================================================================
# TASK GENERATION
# ==============================================================================


def generate_tasks_for_patient_date(
    db: Session, patient_id: int, target_date: date
) -> List[DailyTask]:
    """
    Generate daily tasks for a patient for a specific date.

    Logic:
    1. Find active rehab plan for patient
    2. Get all active exercises in plan
    3. Filter by frequency (which days)
    4. Create DailyTask for each (if not exists)
    5. Return all tasks for that date
    """

    # Get patient's active plan
    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.is_approved == True,
            RehabPlan.status == "active",
        )
        .order_by(RehabPlan.created_at.desc())
        .first()
    )

    if not plan:
        return []

    # Get active exercises for this plan
    exercises = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan.id, PlanExercise.is_active == True)
        .order_by(PlanExercise.sort_order)
        .all()
    )

    created_tasks = []

    for exercise in exercises:
        dose_modifier = 1.0  # Default: no adjustment
        # Check if exercise should run on this date (structured days_per_week
        # first, localized frequency label as fallback).
        if not should_exercise_run_on_date(
            exercise.frequency,
            target_date,
            days_per_week=getattr(exercise, "days_per_week", None),
        ):
            continue

        # Check if task already exists for this exercise on this date
        existing_task = (
            db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient_id,
                DailyTask.plan_exercise_id == exercise.id,
                DailyTask.scheduled_date == target_date,
            )
            .first()
        )

        if existing_task:
            created_tasks.append(existing_task)
            continue

        # Create new task with video snapshot (v0.6.0)
        new_task = DailyTask(
            patient_id=patient_id,
            clinic_id=plan.clinic_id,
            plan_id=plan.id,
            plan_exercise_id=exercise.id,
            scheduled_date=target_date,
            # Exercise info snapshot
            exercise_name=exercise.exercise_name,
            exercise_description=exercise.exercise_description,
            prescribed_sets=max(1, int(exercise.sets * dose_modifier))
            if exercise.sets
            else exercise.sets,
            prescribed_reps=max(1, int(exercise.reps * dose_modifier))
            if exercise.reps
            else exercise.reps,
            prescribed_hold_seconds=exercise.hold_seconds,
            prescribed_duration_minutes=exercise.duration_minutes,
            # Video binding snapshot (ensures patient sees video even if plan changes)
            exercise_video_url=exercise.video_url,
            exercise_thumbnail_url=exercise.thumbnail_url,
            video_source=exercise.video_source,
            video_evidence_level=exercise.video_evidence_level,
            # Safety thresholds snapshot
            stop_if_pain_exceeds=exercise.stop_if_pain_exceeds,
            precautions=exercise.precautions,
            contraindications=exercise.contraindications,
            status="pending",
        )

        db.add(new_task)
        created_tasks.append(new_task)

    db.commit()

    # Refresh to get IDs
    for task in created_tasks:
        db.refresh(task)

    return created_tasks


def get_today_tasks_for_patient(db: Session, patient_id: int) -> List[DailyTask]:
    """
    Get (or generate) today's tasks for a patient.
    """
    today = clinic_today()
    return generate_tasks_for_patient_date(db, patient_id, today)


# ==============================================================================
# TASK MANAGEMENT
# ==============================================================================


def start_task(
    db: Session, task_id: int, patient_id: int, pain_level_before: Optional[int] = None
) -> Optional[DailyTask]:
    """
    Mark a task as started with optional pre-exercise pain level.
    """
    task = _require_task_execution_allowed(db, task_id, patient_id)

    if not task:
        return None

    if task.status == "completed":
        raise TaskExecutionBlocked("A completed task cannot be started again.")
    if task.status == "flagged":
        raise TaskExecutionBlocked("A safety-flagged task requires clinician review.")
    if task.started_at is None:
        task.started_at = datetime.now(timezone.utc)
    task.status = "in_progress"
    if pain_level_before is not None:
        task.pain_level_before = pain_level_before

    db.commit()
    db.refresh(task)

    return task


def complete_task(
    db: Session,
    task_id: int,
    patient_id: int,
    completed_sets: Optional[int],
    completed_reps: Optional[int],
    completed_duration_minutes: Optional[int] = None,
    pain_level_after: Optional[int] = None,
    difficulty_rating: Optional[int] = None,
    patient_notes: Optional[str] = None,
    status: str = "completed",
    caregiver_context: Optional[CaregiverCompletionContext] = None,
    offline_context: Optional[OfflineCompletionContext] = None,
    commit: bool = True,
) -> Optional[DailyTask]:
    """
    Complete a task with actual performance data.
    """
    task = _require_task_execution_allowed(db, task_id, patient_id)

    if not task:
        return None

    if task.status == "completed":
        if caregiver_context is not None:
            raise TaskExecutionBlocked("A completed task cannot be logged again by a caregiver.")
        return task
    if task.status == "flagged":
        raise TaskExecutionBlocked("A safety-flagged task requires clinician review.")
    if caregiver_context is not None and offline_context is not None:
        raise TaskExecutionBlocked("A task completion cannot have two execution sources.")
    if task.started_at is None and caregiver_context is None and offline_context is None:
        raise TaskExecutionBlocked("Start the task before recording completion.")
    if task.prescribed_sets is not None and completed_sets is None:
        raise TaskExecutionBlocked("Record completed sets for this prescribed task.")
    if task.prescribed_reps is not None and completed_reps is None:
        raise TaskExecutionBlocked("Record completed repetitions for this prescribed task.")
    if task.prescribed_duration_minutes is not None and completed_duration_minutes is None:
        raise TaskExecutionBlocked("Record completed minutes for this prescribed task.")

    server_now = datetime.now(timezone.utc)
    completed_at = offline_context.observed_at if offline_context is not None else server_now
    if task.started_at is None:
        task.started_at = completed_at
    task.status = status
    task.completed_sets = completed_sets
    task.completed_reps = completed_reps
    task.completed_duration_minutes = completed_duration_minutes
    task.completed_at = completed_at

    if caregiver_context is not None:
        task.logged_by_user_id = caregiver_context.user_id
        task.assistance_level = caregiver_context.assistance_level
        task.assisted_by_caregiver_link_id = caregiver_context.caregiver_link_id
        task.assistance_notes = caregiver_context.assistance_notes
        task.caregiver_logged_at = completed_at
    if offline_context is not None:
        task.offline_completed = True
        task.offline_sync_id = offline_context.sync_id
        task.synced_at = server_now

    if pain_level_after is not None:
        task.pain_level_after = pain_level_after
    if difficulty_rating is not None:
        task.difficulty_rating = difficulty_rating
    if patient_notes:
        task.patient_notes = patient_notes

    # v0.6.0 - Automatic red flag checking
    is_flagged, flag_reason = task.check_red_flags()
    if is_flagged:
        task.red_flag_triggered = True
        task.red_flag_reason = flag_reason
        task.status = "flagged"

    # CRITICAL-10 FIX: Integrate SafetyMonitor for comprehensive safety analysis
    try:
        safety_monitor = get_safety_monitor(db)
        # Analyze pain trends (detects 3+ consecutive high-pain sessions)
        pain_analysis = safety_monitor.analyze_pain_trend(patient_id)
        if pain_analysis.get("alert_level") == "high":
            task.red_flag_triggered = True
            task.red_flag_reason = pain_analysis.get("reason", "Escalating pain trend detected")
            task.status = "flagged"
    except Exception as exc:
        db.rollback()
        raise TaskSafetyEvaluationFailed(
            "Task completion was not saved because safety evaluation was unavailable."
        ) from exc
    if commit:
        db.commit()
        db.refresh(task)
        review_unjudged_pain(db, task)
    else:
        db.flush()  # the caller commits, then calls review_unjudged_pain

    return task


def review_unjudged_pain(db: Session, task: Optional[DailyTask]) -> None:
    """Send reported exercise pain to clinician review when the plan states no
    stop threshold for the exercise (a check-in's pain is reviewed the same way).

    Runs after the completion is committed: a failed review write never loses
    the completion, and `raise_review` records its own failure outcome.
    """
    if (
        task is None
        or task.status not in {"completed", "partial"}
        or not task.pain_level_after
        or task.stop_if_pain_exceeds is not None
    ):
        return
    try:
        from app.models.patient import Patient
        from app.services.checkin_review import raise_review, router_dispatch
        from app.services.daily_log_repo import get_or_create_daily_log

        patient = db.query(Patient).filter(Patient.id == task.patient_id).first()
        raise_review(
            db,
            get_or_create_daily_log(db, task.patient_id, clinic_today()),
            review_code="PLAN_STOP_THRESHOLD_UNAVAILABLE",
            trigger_pain_score=task.pain_level_after,
            dispatch=router_dispatch(db, patient=patient, pain_score=task.pain_level_after),
        )
    except Exception:
        logger.exception("exercise pain review failed; task %s completion is kept", task.id)
        db.rollback()


def skip_task(
    db: Session, task_id: int, patient_id: int, reason: Optional[str] = None
) -> Optional[DailyTask]:
    """
    Skip a task with optional reason.
    """
    task = _require_task_execution_allowed(db, task_id, patient_id)

    if not task:
        return None

    if task.status in {"completed", "flagged"}:
        raise TaskExecutionBlocked("A completed or safety-flagged task cannot be skipped.")
    if task.status == "skipped":
        return task

    task.status = "skipped"
    task.completed_at = datetime.now(timezone.utc)
    if reason:
        task.patient_notes = reason

    db.commit()
    db.refresh(task)

    return task


# ==============================================================================
# PROGRESS CALCULATION
# ==============================================================================


def calculate_today_progress(tasks: List[DailyTask]) -> dict:
    """
    Calculate completion progress for a list of tasks.
    """
    total = len(tasks)
    if total == 0:
        return {
            "total_tasks": 0,
            "completed_tasks": 0,
            "pending_tasks": 0,
            "skipped_tasks": 0,
            "partial_tasks": 0,
            "completion_percentage": 0.0,
        }

    completed = sum(1 for t in tasks if t.status == "completed")
    pending = sum(1 for t in tasks if t.status == "pending")
    skipped = sum(1 for t in tasks if t.status == "skipped")
    partial = sum(1 for t in tasks if t.status == "partial")

    # Completion % = (completed + partial*0.5) / total * 100
    completion_pct = ((completed + partial * 0.5) / total) * 100

    return {
        "total_tasks": total,
        "completed_tasks": completed,
        "pending_tasks": pending,
        "skipped_tasks": skipped,
        "partial_tasks": partial,
        "completion_percentage": round(completion_pct, 1),
    }
