"""
Patient Home Dashboard - Consolidated API Endpoint
===================================================
Single endpoint that returns all data needed for patient home screen.
"""

from datetime import datetime, timezone, date, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func, case
from pydantic import BaseModel

from app.db.database import get_db
from app.api.deps import require_patient, get_user_id_as_int, get_current_clinic_id
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.daily_task import DailyTask
from app.models.plan_exercise import PlanExercise
from app.models.notification import Notification
from app.domain.plan.lifecycle import PATIENT_VISIBLE_STATUSES
from app.core.messages import get_message, MessageKey
from app.core.clinic_time import clinic_today

router = APIRouter(prefix="/patient", tags=["Patient App"])

# Cutover (Design 1): an approved-but-undelivered plan is NOT patient-visible.
# Single source of truth = PATIENT_VISIBLE_STATUSES (excludes 'approved').
_ACTIVE_PLAN_STATUSES = tuple(s.value for s in PATIENT_VISIBLE_STATUSES)
_NOTIFICATION_ICONS = {
    "exercise_reminder": "bell",
    "plan_updated": "document",
    "streak": "trophy",
    "achievement": "star",
    "doctor_message": "chat",
    "system": "info",
}


class PlanStatusCard(BaseModel):
    status: str
    status_label: str
    is_active: bool


class TodayExercisesCard(BaseModel):
    completed: int
    total: int
    remaining: int


class StreakCard(BaseModel):
    days: int
    label: str


class OverallProgressCard(BaseModel):
    percentage: int
    label: str


class ExerciseItem(BaseModel):
    id: int
    task_id: int
    name: str
    sets: int
    reps: int
    duration_minutes: int
    is_completed: bool
    status: str


class WeeklyProgressCard(BaseModel):
    recovery_score: int
    this_week_completed: int
    this_week_total: int
    improvement_percent: int


class NotificationItem(BaseModel):
    id: int
    title: str
    message: str
    type: str
    icon: str
    created_at: Optional[str] = None
    is_read: bool


class PatientHomeResponse(BaseModel):
    plan_status: PlanStatusCard
    today_exercises: TodayExercisesCard
    streak: StreakCard
    overall_progress: OverallProgressCard
    exercises: List[ExerciseItem]
    weekly_progress: WeeklyProgressCard
    notifications: List[NotificationItem]
    unread_count: int


def _calculate_streak(db: Session, patient_id: int, clinic_id: int) -> int:
    today = clinic_today()
    cutoff = today - timedelta(days=365)

    # Single query: per-day counts of total and completed tasks over the last 365 days.
    rows = (
        db.query(
            DailyTask.scheduled_date,
            func.count(DailyTask.id).label("total"),
            func.sum(case((DailyTask.completed_at.isnot(None), 1), else_=0)).label("completed"),
        )
        .filter(
            DailyTask.patient_id == patient_id,
            DailyTask.clinic_id == clinic_id,
            DailyTask.scheduled_date >= cutoff,
            DailyTask.scheduled_date <= today,
        )
        .group_by(DailyTask.scheduled_date)
        .order_by(DailyTask.scheduled_date.desc())
        .all()
    )

    # Build a lookup keyed by date for O(1) access.
    by_date: dict[date, tuple[int, int]] = {r.scheduled_date: (r.total, r.completed) for r in rows}

    streak = 0
    check_date = today

    # Mirror the original semantics exactly:
    # - today with no tasks: skip to yesterday (not a streak-break).
    # - any other day with no tasks: streak ends.
    # - day where all tasks are completed (total == completed): count it.
    # - day where any task is incomplete: streak ends.
    if check_date not in by_date:
        check_date -= timedelta(days=1)

    while streak < 365:
        if check_date not in by_date:
            break
        total, completed = by_date[check_date]
        if total == 0 or completed < total:
            break
        streak += 1
        check_date -= timedelta(days=1)

    return streak


def _calculate_overall_progress(
    db: Session, patient_id: int, clinic_id: int, plan: Optional[RehabPlan]
) -> int:
    if not plan:
        return 0
    total = (
        db.query(func.count(DailyTask.id))
        .filter(
            DailyTask.patient_id == patient_id,
            DailyTask.clinic_id == clinic_id,
            DailyTask.plan_id == plan.id,
        )
        .scalar()
        or 0
    )
    if not total:
        return 0
    done = (
        db.query(func.count(DailyTask.id))
        .filter(
            DailyTask.patient_id == patient_id,
            DailyTask.clinic_id == clinic_id,
            DailyTask.plan_id == plan.id,
            DailyTask.completed_at.isnot(None),
        )
        .scalar()
        or 0
    )
    return int(done * 100 / total)


def _get_weekly_stats(db: Session, patient_id: int, clinic_id: int) -> dict:
    today = clinic_today()
    week_start = today - timedelta(days=today.weekday())
    this_week = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id == patient_id,
            DailyTask.clinic_id == clinic_id,
            DailyTask.scheduled_date >= week_start,
            DailyTask.scheduled_date <= today,
        )
        .all()
    )
    total = len(this_week)
    completed = sum(1 for t in this_week if t.completed_at)

    last_week_start = week_start - timedelta(days=7)
    last_week_end = week_start - timedelta(days=1)
    last_week = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id == patient_id,
            DailyTask.clinic_id == clinic_id,
            DailyTask.scheduled_date >= last_week_start,
            DailyTask.scheduled_date <= last_week_end,
        )
        .all()
    )
    lw_total = len(last_week)
    lw_completed = sum(1 for t in last_week if t.completed_at)

    rate_now = (completed * 100 / total) if total else 0
    rate_then = (lw_completed * 100 / lw_total) if lw_total else 0
    return {
        "completed": completed,
        "total": total,
        "improvement": int(rate_now - rate_then),
    }


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


@router.get("/home", response_model=PatientHomeResponse)
def get_patient_home(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = get_user_id_as_int(token_data)

    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == user_id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient.id,
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version.is_(True),
            RehabPlan.status.in_(_ACTIVE_PLAN_STATUSES),
        )
        .order_by(RehabPlan.created_at.desc(), RehabPlan.id.desc())
        .first()
    )

    plan_status = PlanStatusCard(
        status=plan.status if plan else "none",
        status_label=(plan.status if plan else "none"),
        is_active=bool(plan and plan.status in _ACTIVE_PLAN_STATUSES),
    )

    today = clinic_today()
    today_tasks: list[DailyTask] = []
    if plan:
        today_tasks = (
            db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient.id,
                DailyTask.clinic_id == clinic_id,
                DailyTask.scheduled_date == today,
                DailyTask.plan_id == plan.id,
            )
            .all()
        )

    if today_tasks:
        completed_count = sum(1 for t in today_tasks if t.completed_at)
        total_count = len(today_tasks)
        exercises = [
            ExerciseItem(
                id=task.plan_exercise_id or task.id,
                task_id=task.id,
                name=task.exercise_name or "Exercise",
                sets=task.prescribed_sets or 0,
                reps=task.prescribed_reps or 0,
                duration_minutes=task.prescribed_duration_minutes or 10,
                is_completed=task.completed_at is not None,
                status="completed" if task.completed_at else "pending",
            )
            for task in today_tasks
        ]
    elif plan:
        plan_exercises = (
            db.query(PlanExercise)
            .filter(
                PlanExercise.plan_id == plan.id,
                PlanExercise.is_active.is_(True),
            )
            .all()
        )
        completed_count = 0
        total_count = len(plan_exercises)
        exercises = [
            ExerciseItem(
                id=pe.id,
                task_id=pe.id,
                name=pe.exercise_name or "Exercise",
                sets=pe.sets or 0,
                reps=pe.reps or 0,
                duration_minutes=pe.duration_minutes or 10,
                is_completed=False,
                status="pending",
            )
            for pe in plan_exercises
        ]
    else:
        completed_count = 0
        total_count = 0
        exercises = []

    today_exercises = TodayExercisesCard(
        completed=completed_count,
        total=total_count,
        remaining=max(0, total_count - completed_count),
    )

    streak_days = _calculate_streak(db, patient.id, clinic_id)
    streak = StreakCard(days=streak_days, label="streak")

    progress_pct = _calculate_overall_progress(db, patient.id, clinic_id, plan)
    overall_progress = OverallProgressCard(percentage=progress_pct, label="overall")

    weekly_stats = _get_weekly_stats(db, patient.id, clinic_id)
    weekly_progress = WeeklyProgressCard(
        recovery_score=progress_pct,
        this_week_completed=weekly_stats["completed"],
        this_week_total=weekly_stats["total"],
        improvement_percent=weekly_stats["improvement"],
    )

    notifications_query = (
        db.query(Notification)
        .filter(Notification.user_id == user_id)
        .order_by(Notification.created_at.desc())
        .limit(5)
        .all()
    )
    notifications = [
        NotificationItem(
            id=n.id,
            title=n.title or "",
            message=n.body or "",
            type=n.notification_type or "system",
            icon=_NOTIFICATION_ICONS.get(n.notification_type or "", "bell"),
            created_at=_iso(n.created_at),
            is_read=n.read_at is not None,
        )
        for n in notifications_query
    ]
    unread_count = (
        db.query(func.count(Notification.id))
        .filter(
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
        .scalar()
        or 0
    )

    return PatientHomeResponse(
        plan_status=plan_status,
        today_exercises=today_exercises,
        streak=streak,
        overall_progress=overall_progress,
        exercises=exercises,
        weekly_progress=weekly_progress,
        notifications=notifications,
        unread_count=unread_count,
    )
