"""
Session Completion Endpoint - CRITICAL-04 FIX
Tracks rehabilitation session completion and metrics.
"""

from app.core.clinic_time import clinic_today
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func
from app.db.database import get_db
from app.api.deps import get_current_user
from app.models.user import User
from app.models.patient import Patient
from app.models.daily_task import DailyTask
from pydantic import BaseModel, Field
from typing import Optional, List
from app.core.messages import get_message, MessageKey

from app.schemas.responses import SessionTodayResponse
from app.schemas.tasks import TaskCompleteRequest
from app.services.task_service import (
    TaskExecutionBlocked,
    TaskSafetyEvaluationFailed,
    complete_task,
    review_unjudged_pain,
)

router = APIRouter()


class SessionTaskCompletion(TaskCompleteRequest):
    task_id: int = Field(..., gt=0)


class SessionCompleteRequest(BaseModel):
    tasks: List[SessionTaskCompletion] = Field(default_factory=list)
    task_ids: List[int] = Field(default_factory=list)
    session_duration_minutes: Optional[int] = Field(default=None, ge=0, le=1440)
    overall_pain_level: Optional[int] = Field(default=None, ge=0, le=10)
    notes: Optional[str] = Field(default=None, max_length=500)


class SessionCompleteResponse(BaseModel):
    status: str
    tasks_completed: int
    total_tasks_today: int
    completion_percentage: float
    session_duration_minutes: Optional[int]
    message: str


@router.post("/complete", response_model=SessionCompleteResponse)
def complete_session(
    request: SessionCompleteRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    CRITICAL-04 FIX: Mark multiple tasks as complete in a session.
    Tracks session metrics and updates task completion status.
    """
    # Get patient
    patient = db.query(Patient).filter(Patient.user_id == current_user.id).first()
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    if request.task_ids or not request.tasks:
        raise HTTPException(
            status_code=409,
            detail="Record actual performance for each task before completing a session.",
        )
    if len({item.task_id for item in request.tasks}) != len(request.tasks):
        raise HTTPException(status_code=422, detail="A session cannot contain duplicate task IDs.")

    completed_count = 0
    performed = []
    response_status = "success"
    try:
        for item in request.tasks:
            if item.status not in {"completed", "partial"}:
                raise TaskExecutionBlocked("Session completion only accepts performed tasks.")
            task = complete_task(
                db=db,
                task_id=item.task_id,
                patient_id=patient.id,
                completed_sets=item.completed_sets,
                completed_reps=item.completed_reps,
                completed_duration_minutes=item.completed_duration_minutes,
                pain_level_after=item.pain_level_after,
                difficulty_rating=item.difficulty_rating,
                patient_notes=item.patient_notes,
                status=item.status,
                commit=False,
            )
            if task is None:
                raise HTTPException(status_code=404, detail="Task not found")
            performed.append(task)
            if task.status == "completed":
                completed_count += 1
            if task.status == "flagged":
                response_status = "safety_review_required"
                break
        db.commit()
        for task in performed:
            review_unjudged_pain(db, task)
    except TaskExecutionBlocked as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TaskSafetyEvaluationFailed as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HTTPException:
        db.rollback()
        raise

    # Get today's completion stats
    today = clinic_today()
    total_today = (
        db.query(func.count(DailyTask.id))
        .filter(DailyTask.patient_id == patient.id, DailyTask.scheduled_date == today)
        .scalar()
        or 0
    )

    completed_today = (
        db.query(func.count(DailyTask.id))
        .filter(
            DailyTask.patient_id == patient.id,
            DailyTask.scheduled_date == today,
            DailyTask.is_completed == True,
        )
        .scalar()
        or 0
    )

    completion_pct = (completed_today / total_today * 100) if total_today > 0 else 0

    return SessionCompleteResponse(
        status=response_status,
        tasks_completed=completed_count,
        total_tasks_today=total_today,
        completion_percentage=round(completion_pct, 1),
        session_duration_minutes=request.session_duration_minutes,
        message=f"Session recorded. {completed_today}/{total_today} tasks completed today.",
    )


@router.get("/today", response_model=SessionTodayResponse)
def get_today_sessions(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Get today's task summary for session planning."""
    patient = db.query(Patient).filter(Patient.user_id == current_user.id).first()
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    today = clinic_today()
    tasks = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient.id, DailyTask.scheduled_date == today)
        .all()
    )

    return {
        "date": today.isoformat(),
        "total_tasks": len(tasks),
        "completed": sum(1 for t in tasks if t.is_completed),
        "pending": sum(1 for t in tasks if not t.is_completed),
        "tasks": [
            {
                "id": t.id,
                "exercise_name": t.exercise_name,
                "status": t.status,
                "is_completed": t.is_completed,
            }
            for t in tasks
        ],
    }
