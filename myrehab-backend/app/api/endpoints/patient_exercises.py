"""
Patient Exercises - Consolidated API Endpoint
=============================================
Single endpoint that returns all data needed for "Video mashqlar" screen.
Combines: exercise stats, exercise library with video links.

Mobile-optimized: Reduces API calls.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import Optional, List
from pydantic import BaseModel

from app.db.database import get_db
from app.schemas.responses import GenericEndpointResponse
from app.api.deps import require_patient, get_user_id_as_int, get_current_clinic_id
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.daily_task import DailyTask
from app.models.plan_exercise import PlanExercise
from app.models.exercise_library import ExerciseLibrary
from app.domain.plan.lifecycle import PATIENT_VISIBLE_STATUSES
from app.core.messages import get_message, MessageKey
from app.core.clinic_time import clinic_today
from app.core.exercise_locale import stored_instruction
from app.schemas.tasks import TaskCompleteRequest, TaskStartRequest
from app.services.task_service import (
    TaskExecutionBlocked,
    TaskSafetyEvaluationFailed,
    complete_task,
    start_task,
)

router = APIRouter(prefix="/patient", tags=["Patient App"])


def _patient_instruction(plan_exercise, library_row, language: str | None) -> str | None:
    """Approved patient-specific wording takes precedence over registry defaults."""
    prescribed = getattr(plan_exercise, "exercise_description", None)
    if isinstance(prescribed, str) and prescribed.strip():
        return prescribed
    return stored_instruction(getattr(library_row, "instructions", None), language)


def _registry_exercises_for_tasks(
    db: Session, tasks: List[DailyTask]
) -> dict[str, ExerciseLibrary]:
    """Resolve registry rows without treating localized display text as identity."""
    plan_exercise_ids = {
        task.plan_exercise_id for task in tasks if task.plan_exercise_id is not None
    }
    if not plan_exercise_ids:
        return {}
    plan_exercises = db.query(PlanExercise).filter(PlanExercise.id.in_(plan_exercise_ids)).all()
    registry_ids = {row.exercise_id for row in plan_exercises if row.exercise_id}
    if not registry_ids:
        return {}
    return {
        row.exercise_id: row
        for row in db.query(ExerciseLibrary)
        .filter(ExerciseLibrary.exercise_id.in_(registry_ids))
        .all()
    }


# ============================================================================
# RESPONSE SCHEMAS
# ============================================================================


class TotalExercisesCard(BaseModel):
    count: int
    label: str


class TodayScheduleCard(BaseModel):
    completed: int
    total: int
    label: str


class TotalDurationCard(BaseModel):
    minutes: int
    label: str


class VideoExerciseItem(BaseModel):
    id: int
    task_id: Optional[int] = None
    name: str
    sets: Optional[int]
    reps: Optional[int]
    duration_minutes: Optional[int]
    is_completed: bool
    status: str
    video_url: Optional[str]
    thumbnail_url: Optional[str]
    instructions: Optional[str]
    target_muscles: Optional[str]
    scheduled_today: bool = False


class PatientExercisesResponse(BaseModel):
    # Top stat cards
    total_exercises: TotalExercisesCard
    today_schedule: TodayScheduleCard
    total_duration: TotalDurationCard

    # Exercise library
    exercises: List[VideoExerciseItem]

    # Plan info
    plan_id: Optional[int]
    plan_status: Optional[str]


# ============================================================================
# MAIN ENDPOINT
# ============================================================================


def _is_our_storage_host(url: str | None) -> bool:
    """True when *url* is served by OUR configured video host.

    THE COMPARISON TARGET MATTERS, and my first version got it wrong. It
    compared the plan row's URL against the REGISTRY ROW's URL and called a
    match "a host we serve" -- which is only true if the registry row is itself
    ours. `POST/PUT /admin/registry/exercises` accepts `video_url` with NO host
    validation at all (unlike `plan_exercises.validate_video_url`, which
    whitelists YouTube/Vimeo/Dailymotion), so a registry row can legitimately
    hold a third-party URL. Proven by probe: with a SAS configured, a
    registry-sourced YouTube URL received our storage token.

    The answer is not "does it match the other row" but "is it ours", and the
    only thing that can say so is `VIDEO_BASE_URL`. With no host configured
    nothing is ours, so nothing gets the token -- which is the correct
    fail-safe: a video without its SAS is broken, our storage credential handed
    to a host we do not run is a leak, and the second is much worse.
    """
    from urllib.parse import urlsplit

    from app.core.config import get_settings

    try:
        base = (getattr(get_settings(), "VIDEO_BASE_URL", "") or "").strip()
        if not base:
            return False
        parsed = urlsplit(url or "")
        ours = urlsplit(base).netloc.lower()
        theirs = parsed.netloc.lower()
    except Exception:  # noqa: BLE001 - an unparseable value is not ours
        return False
    # THE SCHEME MATTERS AS MUCH AS THE HOST.
    #
    # The host allowlist defeats every lookalike, but it compared only netloc --
    # so `http://ourhost/a.mp4` and the scheme-relative `//ourhost/a.mp4` both
    # matched and received the storage SAS. A read-capable token sent in
    # cleartext is capturable by anyone on the path, and the admin registry
    # accepts `video_url` with no validation, so a row can hold either form.
    if parsed.scheme != "https":
        return False
    return bool(ours) and ours == theirs


def _approved_without_video(plan, plan_exercise) -> bool:
    """Resolve a server media decision for this exact persisted plan row."""
    if (
        plan is None
        or plan_exercise is None
        or not plan.is_approved
        or plan_exercise.plan_id != plan.id
        or plan_exercise.clinic_id != plan.clinic_id
    ):
        return False
    import json

    try:
        raw = plan.ai_raw_response
        raw = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(raw, dict):
            return False
        phase_number = int(plan_exercise.phase_number)
        # The writer persists this ordinal with the plan's phase number.
        exercise_index = int(plan_exercise.sort_order) - phase_number * 100
        for phase_index, phase in enumerate(raw.get("phases") or []):
            if (
                not isinstance(phase, dict)
                or int(phase.get("phase_number") or phase_index + 1) != phase_number
            ):
                continue
            exercises = phase.get("exercises") or []
            if not isinstance(exercises, list) or not 0 <= exercise_index < len(exercises):
                return False
            exercise = exercises[exercise_index]
            if (
                not isinstance(exercise, dict)
                or (exercise.get("name") or "") != plan_exercise.exercise_name
                or str(exercise.get("video_url") or "").strip()
            ):
                return False
            path = f"phases.{phase_index}.exercises.{exercise_index}"
            bindings = ((raw.get("__meta") or {}).get("safety") or {}).get("media_bindings") or []
            return any(
                isinstance(binding, dict)
                and binding.get("claim_path") == path
                and binding.get("media_state") == "NOT_REQUIRED"
                for binding in bindings
            )
    except (TypeError, ValueError, AttributeError):
        return False
    return False


def _patient_visible_video(
    plan_exercise, library_row, *, without_video: bool = False
) -> str | None:
    """Resolve an existing plan attachment against current content authority.

    A recorded Doctor attachment remains plan-scoped. Registry availability
    alone never authorizes patient playback or fills an empty approved field.
    """
    if without_video:
        # The approved absence wins over a registry update or older writer
        # fallback, just as an explicitly attached demonstration does.
        return None
    from app.services.delivered_media_authority import patient_video
    return patient_video(plan_exercise, library_row, without_video=without_video)


@router.get("/exercises", response_model=PatientExercisesResponse)
def get_patient_exercises(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get today's exercises for the patient app (stats + video links)."""
    user_id = get_user_id_as_int(token_data)

    # Get patient
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    # Get active plan
    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient.id,
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version == True,
            RehabPlan.status.in_([s.value for s in PATIENT_VISIBLE_STATUSES]),
        )
        .order_by(RehabPlan.created_at.desc(), RehabPlan.id.desc())
        .first()
    )

    today = clinic_today()
    today_tasks: list[DailyTask] = []
    if plan:
        today_tasks = (
            db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient.id,
                DailyTask.plan_id == plan.id,
                DailyTask.scheduled_date == today,
                DailyTask.clinic_id == clinic_id,
            )
            .all()
        )
    tasks = today_tasks
    today_completed = sum(1 for t in today_tasks if t.completed_at)
    today_total = len(today_tasks)

    # Map plan_exercise_id → today's task (for "Mark as done" wiring).
    today_task_by_pe: dict[int, DailyTask] = {}
    for t in today_tasks:
        if t.plan_exercise_id is not None:
            today_task_by_pe[t.plan_exercise_id] = t

    total_exercises_count = len(tasks)
    total_duration = sum(
        t.prescribed_duration_minutes
        for t in today_tasks
        if t.prescribed_duration_minutes is not None
    )

    # Resolve registry content through the stable relational path
    # DailyTask.plan_exercise_id -> PlanExercise.exercise_id ->
    # ExerciseLibrary.exercise_id.  Exercise names are localized display text
    # and must never be used as identity (Russian/Uzbek names do not equal the
    # registry's English canonical_name).
    plan_exercise_by_id = {}
    plan_exercise_ids = {
        task.plan_exercise_id for task in tasks if task.plan_exercise_id is not None
    }
    if plan_exercise_ids:
        plan_exercise_by_id = {
            row.id: row
            for row in db.query(PlanExercise).filter(PlanExercise.id.in_(plan_exercise_ids)).all()
        }
    exercise_by_id = _registry_exercises_for_tasks(db, tasks)

    from app.services.delivered_media_authority import plan_media_urls
    media_urls = plan_media_urls(db, plan_exercise_by_id.values())
    exercises = []
    for task in tasks:
        plan_exercise = plan_exercise_by_id.get(task.plan_exercise_id)
        without_video = _approved_without_video(plan, plan_exercise)
        library_row = (
            exercise_by_id.get(plan_exercise.exercise_id)
            if plan_exercise is not None and plan_exercise.exercise_id
            else None
        )
        today_task = today_task_by_pe.get(task.plan_exercise_id) if task.plan_exercise_id else None
        scheduled_today = today_task is not None
        is_completed = (
            today_task.completed_at is not None if today_task else task.completed_at is not None
        )
        task_id_for_mutation = today_task.id if today_task else None

        exercises.append(
            VideoExerciseItem(
                id=task.plan_exercise_id or task.id,
                task_id=task_id_for_mutation,
                name=task.exercise_name
                or (library_row.canonical_name if library_row else "Exercise"),
                sets=task.prescribed_sets,
                reps=task.prescribed_reps,
                duration_minutes=task.prescribed_duration_minutes,
                is_completed=is_completed,
                status="completed" if is_completed else "pending",
                # Batch projection checks both current catalogue review and the
                # review captured in this approved plan. No registry fallback.
                video_url=None if without_video else media_urls.get(task.plan_exercise_id),
                thumbnail_url=(
                    getattr(plan_exercise, "thumbnail_url", None)
                    if not without_video and media_urls.get(task.plan_exercise_id)
                    else None
                ),
                instructions=_patient_instruction(
                    plan_exercise, library_row, getattr(plan, "output_language", None)
                ),
                target_muscles=library_row.body_region if library_row else None,
                scheduled_today=scheduled_today,
            )
        )

    return PatientExercisesResponse(
        total_exercises=TotalExercisesCard(
            count=total_exercises_count,
            label="total",
        ),
        today_schedule=TodayScheduleCard(
            completed=today_completed,
            total=today_total,
            label="today",
        ),
        total_duration=TotalDurationCard(
            minutes=total_duration,
            label="duration",
        ),
        exercises=exercises,
        plan_id=plan.id if plan else None,
        plan_status=plan.status if plan else None,
    )


@router.post("/exercises/{task_id}/start", response_model=GenericEndpointResponse)
def start_exercise(
    task_id: int,
    request: Optional[TaskStartRequest] = None,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Mark an exercise task as started.

    `complete_exercise` is refused with 409 until this has run: the execution
    gate added in 76a8da2a requires `started_at`, and the web path got its
    paired `/start` in that same commit while this one did not.

    The clinic-scoped lookup mirrors `complete_exercise` rather than leaning on
    `start_task`'s own guard: that guard filters on `patient_id` alone, so a task
    carrying another clinic's `clinic_id` would fail later on the plan check and
    answer 409 where its sibling route answers 404.
    """
    user_id = get_user_id_as_int(token_data)

    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    task = (
        db.query(DailyTask)
        .filter(
            DailyTask.id == task_id,
            DailyTask.patient_id == patient.id,
            DailyTask.clinic_id == clinic_id,
        )
        .first()
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    payload = request or TaskStartRequest()
    try:
        started = start_task(
            db=db,
            task_id=task_id,
            patient_id=patient.id,
            pain_level_before=payload.pain_level_before,
        )
    except TaskExecutionBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if started is None:
        raise HTTPException(status_code=404, detail="Task not found")

    return {
        "status": started.status,
        "task_id": started.id,
        "started_at": started.started_at,
    }


@router.post("/exercises/{task_id}/complete", response_model=GenericEndpointResponse)
def complete_exercise(
    task_id: int,
    request: Optional[TaskCompleteRequest] = None,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Mark an exercise task as completed."""
    user_id = get_user_id_as_int(token_data)

    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    task = (
        db.query(DailyTask)
        .filter(
            DailyTask.id == task_id,
            DailyTask.patient_id == patient.id,
            DailyTask.clinic_id == clinic_id,
        )
        .first()
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    payload = request or TaskCompleteRequest()
    try:
        completed = complete_task(
            db=db,
            task_id=task_id,
            patient_id=patient.id,
            completed_sets=payload.completed_sets,
            completed_reps=payload.completed_reps,
            completed_duration_minutes=payload.completed_duration_minutes,
            pain_level_after=payload.pain_level_after,
            difficulty_rating=payload.difficulty_rating,
            patient_notes=payload.patient_notes,
            status=payload.status,
        )
    except TaskExecutionBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TaskSafetyEvaluationFailed as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if completed is None:
        raise HTTPException(status_code=404, detail="Task not found")

    return {
        "status": completed.status,
        "task_id": completed.id,
        "completed_at": completed.completed_at,
    }
