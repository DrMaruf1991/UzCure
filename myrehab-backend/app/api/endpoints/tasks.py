"""
Tasks API Endpoints
===================
Patient daily tasks management:
- GET /today - Get today's tasks (auto-generated from plan)
- POST /{id}/start - Start a task
- POST /{id}/complete - Complete a task
- POST /{id}/skip - Skip a task
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id
from app.models.patient import Patient
from app.models.daily_task import DailyTask
from app.schemas.tasks import (
    DailyTaskOut,
    TodayTasksResponse,
    TaskStartRequest,
    TaskCompleteRequest,
    TaskSkipRequest,
    TaskProgressOut,
)
from app.services.task_service import (
    get_today_tasks_for_patient,
    start_task,
    complete_task,
    skip_task,
    calculate_today_progress,
    TaskExecutionBlocked,
    TaskSafetyEvaluationFailed,
)
from app.core.messages import get_message, MessageKey
from app.core.clinic_time import clinic_today
# SHADOW FIX: removed
# from app.schemas.responses import DailyTaskOut, TaskProgressOut, TodayTasksResponse


router = APIRouter()


# ==============================================================================
# DB Session: uses app.db.database.get_db (P1-3 fix: shadow removed)
# ==============================================================================


# ==============================================================================
# HELPER: Get Patient from Token
# ==============================================================================


def get_patient_from_token(db: Session, token_data, clinic_id: int) -> Patient:
    """
    Extract patient from JWT token (scoped to the current clinic).
    Raises 403 if not a patient role.
    Raises 404 if patient profile not found.
    """
    if token_data.role != "patient":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.ONLY_PATIENTS_ENDPOINT),
        )

    user_id = token_data.id
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message(MessageKey.INVALID_TOKEN)
        )

    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == token_data.id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )

    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PROFILE_INCOMPLETE)
        )

    return patient


# ==============================================================================
# ENDPOINTS
# ==============================================================================


@router.get("/today", response_model=TodayTasksResponse)
def get_today_tasks(
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get today's tasks for the current patient.

    Tasks are auto-generated from the patient's active rehab plan.
    Only shows exercises scheduled for today based on frequency.

    Returns:
    - List of tasks with completion status
    - Progress summary (total, completed, pending, skipped)
    """
    patient = get_patient_from_token(db, token_data, clinic_id)

    # Get or generate today's tasks
    tasks = get_today_tasks_for_patient(db, patient.id)

    # Calculate progress
    progress = calculate_today_progress(tasks)

    # Resolve entry_type from registry for each task
    task_outputs = []

    from app.services.delivered_media_authority import task_media_urls
    media_urls = task_media_urls(db, tasks)
    for t in tasks:
        dto = DailyTaskOut.model_validate(t)
        dto.exercise_video_url = media_urls.get(t.id)
        if not dto.exercise_video_url:
            dto.exercise_thumbnail_url = None
        # S9: entry_type is not read from the second Python registry
        # (app/services/registries); every delivered task is a registry exercise.
        task_outputs.append(dto)

    return TodayTasksResponse(
        date=clinic_today(),
        total_tasks=progress["total_tasks"],
        completed_tasks=progress["completed_tasks"],
        pending_tasks=progress["pending_tasks"],
        skipped_tasks=progress["skipped_tasks"],
        completion_percentage=progress["completion_percentage"],
        tasks=task_outputs,
    )


@router.post("/{task_id}/start", response_model=TaskProgressOut)
def start_task_endpoint(
    task_id: int,
    request: TaskStartRequest = None,
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Start a task (record pre-exercise pain level).

    This marks the task as "in progress" and records when the patient started.
    Optionally captures pain level before exercise.
    """
    patient = get_patient_from_token(db, token_data, clinic_id)

    pain_before = request.pain_level_before if request else None

    try:
        task = start_task(
            db=db, task_id=task_id, patient_id=patient.id, pain_level_before=pain_before
        )
    except TaskExecutionBlocked as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.TASK_NOT_FOUND_OR_NOT_YOURS),
        )

    return TaskProgressOut(
        task_id=task.id,
        status="started",
        completed_at=None,
        message=f"Started: {task.exercise_name}",
    )


@router.post("/{task_id}/complete", response_model=TaskProgressOut)
def complete_task_endpoint(
    task_id: int,
    request: TaskCompleteRequest,
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Complete a task with actual performance data.

    Records:
    - How many sets/reps the patient actually did
    - Pain level after exercise
    - Difficulty rating (1-5)
    - Optional notes
    """
    patient = get_patient_from_token(db, token_data, clinic_id)

    try:
        task = complete_task(
            db=db,
            task_id=task_id,
            patient_id=patient.id,
            completed_sets=request.completed_sets,
            completed_reps=request.completed_reps,
            completed_duration_minutes=request.completed_duration_minutes,
            pain_level_after=request.pain_level_after,
            difficulty_rating=request.difficulty_rating,
            patient_notes=request.patient_notes,
            status=request.status,
        )
    except TaskExecutionBlocked as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except TaskSafetyEvaluationFailed as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.TASK_NOT_FOUND_OR_NOT_YOURS),
        )

    return TaskProgressOut(
        task_id=task.id,
        status=task.status,
        completed_at=task.completed_at,
        message=f"Completed: {task.exercise_name}",
    )


@router.post("/{task_id}/skip", response_model=TaskProgressOut)
def skip_task_endpoint(
    task_id: int,
    request: TaskSkipRequest = None,
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Skip a task with optional reason.

    Use this when patient cannot do an exercise due to:
    - Pain
    - Fatigue
    - Equipment unavailable
    - Other reasons
    """
    patient = get_patient_from_token(db, token_data, clinic_id)

    reason = request.reason if request else None

    try:
        task = skip_task(db=db, task_id=task_id, patient_id=patient.id, reason=reason)
    except TaskExecutionBlocked as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.TASK_NOT_FOUND_OR_NOT_YOURS),
        )

    return TaskProgressOut(
        task_id=task.id,
        status="skipped",
        completed_at=task.completed_at,
        message=f"Skipped: {task.exercise_name}",
    )


@router.post("/{task_id}/acknowledge-red-flag", response_model=TaskProgressOut)
def acknowledge_red_flag(
    task_id: int,
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Acknowledge a red flag warning for a task.

    This confirms the patient has read and understood the red flag warning
    before proceeding with or skipping the exercise.
    """
    patient = get_patient_from_token(db, token_data, clinic_id)

    task = (
        db.query(DailyTask)
        .filter(DailyTask.id == task_id, DailyTask.patient_id == patient.id)
        .first()
    )

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.TASK_NOT_FOUND_OR_NOT_YOURS),
        )

    task.red_flag_acknowledged = True
    task.red_flag_acknowledged_at = datetime.now(timezone.utc)
    db.commit()

    return TaskProgressOut(
        task_id=task.id,
        status="red_flag_acknowledged",
        completed_at=None,
        message=f"Red flag acknowledged for: {task.exercise_name}",
    )


@router.get("/{task_id}", response_model=DailyTaskOut)
def get_task_detail(
    task_id: int,
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get details of a specific task.
    """
    patient = get_patient_from_token(db, token_data, clinic_id)

    task = (
        db.query(DailyTask)
        .filter(DailyTask.id == task_id, DailyTask.patient_id == patient.id)
        .first()
    )

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.TASK_NOT_FOUND_OR_NOT_YOURS),
        )

    from app.services.delivered_media_authority import task_media_urls
    dto = DailyTaskOut.model_validate(task)
    dto.exercise_video_url = task_media_urls(db, [task]).get(task.id)
    if not dto.exercise_video_url:
        dto.exercise_thumbnail_url = None
    return dto
