"""
Patient Upcoming - Unified Calendar View API
=============================================
Single endpoint combining:
- Exercises (from patient/exercises)
- Tasks (from dashboard)
- Teleconsult sessions (from teleconsult)

Returns sorted timeline for next N days.

Endpoints:
  GET /api/patient/upcoming?days=7 - Get upcoming items for next 7 days
"""

from datetime import datetime, date, timedelta
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict

from app.db.database import get_db
from app.api.deps import require_role, get_current_clinic_id
from app.models.user import User
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.daily_task import DailyTask
from app.models.teleconsultation import TeleconsultSession
from app.core.messages import get_message, MessageKey
from app.core.clinic_time import clinic_today
from app.services.patient_plan_access import current_version_plan_id

router = APIRouter(prefix="/patient", tags=["Patient Upcoming"])


# ============================================================================
# SCHEMAS
# ============================================================================


class UpcomingItem(BaseModel):
    """Single item in upcoming calendar."""

    id: str  # Composite: "exercise_123", "task_456", "session_789"
    item_type: str  # exercise, task, session
    title: str
    subtitle: Optional[str] = None
    scheduled_date: date
    scheduled_time: Optional[str] = None  # HH:MM format
    duration_minutes: Optional[int] = None
    status: str  # pending, completed, cancelled, scheduled
    is_completed: bool = False
    priority: Optional[str] = None  # high, normal, low

    # Type-specific fields
    sets: Optional[int] = None  # For exercises
    reps: Optional[int] = None  # For exercises
    video_url: Optional[str] = None  # For exercises
    session_code: Optional[str] = None  # For teleconsult
    room_url: Optional[str] = None  # For teleconsult
    doctor_name: Optional[str] = None  # For teleconsult

    model_config = ConfigDict(from_attributes=True)


class UpcomingDayGroup(BaseModel):
    """Items grouped by day."""

    date: date
    day_label: str  # "Today", "Tomorrow", "Monday, Mar 31"
    total_items: int
    completed_items: int
    items: List[UpcomingItem]


class UpcomingResponse(BaseModel):
    """Upcoming calendar response."""

    from_date: date
    to_date: date
    total_items: int
    completed_items: int
    days: List[UpcomingDayGroup]


# ============================================================================
# HELPERS
# ============================================================================


def get_patient_from_user(db: Session, user: User, clinic_id: int) -> Patient:
    """Get patient record from user."""
    patient = (
        db.query(Patient).filter(Patient.user_id == user.id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    return patient


def get_day_label(target_date: date) -> str:
    """Get human-readable day label."""
    today = clinic_today()
    tomorrow = today + timedelta(days=1)

    if target_date == today:
        return "Today"
    elif target_date == tomorrow:
        return "Tomorrow"
    else:
        return target_date.strftime("%A, %b %d")


def get_exercises_for_period(
    db: Session, patient: Patient, from_date: date, to_date: date
) -> List[UpcomingItem]:
    """Get exercises scheduled in date range."""
    items = []

    # The patient's CURRENT active plan. This query filtered on status alone
    # and took `.first()`, so once a clinician replaced an active plan the
    # calendar could be composed from the superseded version — a week of
    # exercises the patient had already been taken off.
    #
    # `current_version_plan_id` resolves over the shared patient-readable
    # projection, so this read cannot pick a plan the rest of the API refuses.
    # The `active` requirement is unchanged: a current plan that is delivered
    # but not yet started still contributes no scheduled exercises.
    #
    # Tenancy note: the old query also omitted `RehabPlan.clinic_id`, but
    # `patient` is resolved by `get_patient_from_user`, which filters
    # `Patient.clinic_id`, and the query is bounded to that patient — so no
    # other tenant's rows were ever reachable here. The clinic is passed below
    # because the shared projection takes it, not because a leak was fixed.
    current_plan_id = current_version_plan_id(
        db, patient_id=patient.id, clinic_id=patient.clinic_id
    )
    if current_plan_id is None:
        return items
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == current_plan_id, RehabPlan.status == "active")
        .first()
    )

    if not plan:
        return items

    # Get tasks in date range
    tasks = (
        db.query(DailyTask)
        .filter(
            DailyTask.plan_id == plan.id,
            DailyTask.scheduled_date >= from_date,
            DailyTask.scheduled_date <= to_date,
        )
        .all()
    )

    from app.services.delivered_media_authority import task_media_urls
    media_urls = task_media_urls(db, tasks)
    for task in tasks:
        items.append(
            UpcomingItem(
                id=f"exercise_{task.id}",
                item_type="exercise",
                title=task.exercise_name or task.task_name or "Exercise",
                subtitle=(
                    f"{getattr(task, 'prescribed_sets', None)} sets × {getattr(task, 'prescribed_reps', None)} reps"
                    if getattr(task, "prescribed_sets", None)
                    and getattr(task, "prescribed_reps", None)
                    else None
                ),
                scheduled_date=task.scheduled_date,
                scheduled_time=None,
                duration_minutes=getattr(task, "prescribed_duration_minutes", None),
                status="completed"
                if task.completed_at
                else (getattr(task, "status", None) or "pending"),
                is_completed=bool(task.completed_at),
                sets=getattr(task, "prescribed_sets", None),
                reps=getattr(task, "prescribed_reps", None),
                video_url=media_urls.get(task.id),
            )
        )

    return items


def get_tasks_for_period(
    db: Session, patient: Patient, from_date: date, to_date: date
) -> List[UpcomingItem]:
    """Get general tasks (non-exercise) in date range."""
    # Current DailyTask schema does not expose a distinct non-exercise task type.
    # Return empty list to avoid duplicating exercise items in the unified timeline.
    return []


def get_sessions_for_period(
    db: Session, patient: Patient, from_date: date, to_date: date
) -> List[UpcomingItem]:
    """Get teleconsult sessions in date range."""
    items = []

    # Convert dates to datetime for comparison
    from_datetime = datetime.combine(from_date, datetime.min.time())
    to_datetime = datetime.combine(to_date, datetime.max.time())

    sessions = (
        db.query(TeleconsultSession)
        .filter(
            TeleconsultSession.patient_id == patient.id,
            TeleconsultSession.scheduled_at >= from_datetime,
            TeleconsultSession.scheduled_at <= to_datetime,
            TeleconsultSession.status.in_(["scheduled", "completed"]),
        )
        .all()
    )

    for session in sessions:
        # Get doctor name if available
        doctor_name = None
        if hasattr(session, "doctor") and session.doctor:
            doctor_name = session.doctor.name if hasattr(session.doctor, "name") else None

        items.append(
            UpcomingItem(
                id=f"session_{session.id}",
                item_type="session",
                title=session.title or "Teleconsult Session",
                subtitle=f"Dr. {doctor_name}" if doctor_name else "Appointment",
                scheduled_date=session.scheduled_at.date(),
                scheduled_time=session.scheduled_at.strftime("%H:%M"),
                duration_minutes=session.duration_minutes,
                status=session.status,
                is_completed=session.status == "completed",
                priority="high",
                session_code=session.session_code,
                room_url=session.room_url,
                doctor_name=doctor_name,
            )
        )

    return items


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get("/upcoming", response_model=UpcomingResponse)
def get_upcoming_items(
    days: int = Query(7, ge=1, le=30, description="Number of days to look ahead (1-30)"),
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get unified upcoming calendar for patient.

    Combines exercises, tasks, and teleconsult sessions into a single
    sorted timeline for the next N days.

    Returns items grouped by day with completion status.
    """
    patient = get_patient_from_user(db, current_user, clinic_id)

    # Calculate date range
    from_date = clinic_today()
    to_date = from_date + timedelta(days=days - 1)

    # Get all items
    all_items = []
    all_items.extend(get_exercises_for_period(db, patient, from_date, to_date))
    all_items.extend(get_tasks_for_period(db, patient, from_date, to_date))
    all_items.extend(get_sessions_for_period(db, patient, from_date, to_date))

    # Sort by date, then time, then type priority
    def sort_key(item: UpcomingItem):
        type_priority = {"session": 0, "task": 1, "exercise": 2}
        time_value = item.scheduled_time if item.scheduled_time else "23:59"
        return (item.scheduled_date, time_value, type_priority.get(item.item_type, 3))

    all_items.sort(key=sort_key)

    # Group by day
    days_dict = {}
    for item in all_items:
        day_key = item.scheduled_date
        if day_key not in days_dict:
            days_dict[day_key] = []
        days_dict[day_key].append(item)

    # Create day groups
    day_groups = []
    for current_date in (from_date + timedelta(n) for n in range(days)):
        day_items = days_dict.get(current_date, [])
        completed = sum(1 for item in day_items if item.is_completed)

        day_groups.append(
            UpcomingDayGroup(
                date=current_date,
                day_label=get_day_label(current_date),
                total_items=len(day_items),
                completed_items=completed,
                items=day_items,
            )
        )

    # Calculate totals
    total_items = len(all_items)
    completed_items = sum(1 for item in all_items if item.is_completed)

    return UpcomingResponse(
        from_date=from_date,
        to_date=to_date,
        total_items=total_items,
        completed_items=completed_items,
        days=day_groups,
    )
