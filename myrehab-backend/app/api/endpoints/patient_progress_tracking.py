"""
Patient Progress Tracking - Consolidated API Endpoint
=====================================================
Single endpoint that returns all data needed for "Mening jarayonim" screen.
Combines: progress stats, weekly chart, pain history.

Mobile-optimized: Reduces API calls.
"""

from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List, Optional, Sequence
from pydantic import BaseModel

from app.db.database import get_db
from app.api.deps import require_patient, get_user_id_as_int, get_current_clinic_id
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.daily_task import DailyTask
from app.domain.plan.lifecycle import PATIENT_VISIBLE_STATUSES
from app.core.messages import get_message, MessageKey
from app.core.clinic_time import clinic_today

# One streak for the whole API. This module used to compute its own, one
# query per day, and it broke on rest days -- see app/services/adherence.py.
from app.services.adherence import DONE_STATUSES, DayRecord, current_streak, day_records

router = APIRouter(prefix="/patient", tags=["Patient App"])


# ============================================================================
# RESPONSE SCHEMAS
# ============================================================================


class RecoveryScoreCard(BaseModel):
    score: int
    label: str


class StreakCard(BaseModel):
    days: int
    label: str


class ThisWeekCard(BaseModel):
    completed: int
    total: int
    label: str


class ImprovementCard(BaseModel):
    percent: int
    label: str
    is_positive: bool


class WeeklyChartData(BaseModel):
    recovery_score: int
    this_week_completed: int
    this_week_total: int
    daily_data: List[dict]  # [{day: "Mon", completed: 3, total: 5}, ...]


class PainHistoryItem(BaseModel):
    id: int
    date: str
    pain_level: int
    location: Optional[str]
    notes: Optional[str]


class PatientProgressResponse(BaseModel):
    # Top stat cards
    recovery_score: RecoveryScoreCard
    streak: StreakCard
    this_week: ThisWeekCard
    improvement: ImprovementCard

    # Weekly chart
    weekly_chart: WeeklyChartData

    # Pain history
    pain_history: List[PainHistoryItem]
    has_pain_data: bool


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================


def _clinic_filter(clinic_id: int):
    # Strict tenancy: NULL clinic_id rows are repaired by
    # app/scripts/backfill_daily_task_clinic_id.py before this filter ships.
    return DailyTask.clinic_id == clinic_id


def _get_daily_breakdown(records: Sequence[DayRecord], today: date) -> List[dict]:
    """This week's seven days, read from records already in memory.

    Was seven queries, each loading whole `DailyTask` rows -- fifty columns
    including three text blobs and an encrypted `patient_notes` that Fernet
    decrypts per row -- to count them.
    """
    by_date = {record.date: record for record in records}
    week_start = today - timedelta(days=today.weekday())
    daily_data = []
    for i in range(7):
        day_date = week_start + timedelta(days=i)
        record = by_date.get(day_date)
        daily_data.append(
            {
                "date": day_date.isoformat(),
                "weekday": day_date.weekday(),
                "completed": record.done if record else 0,
                "total": record.scheduled if record else 0,
                "is_today": day_date == today,
                "is_future": day_date > today,
            }
        )
    return daily_data


# ============================================================================
# MAIN ENDPOINT
# ============================================================================


@router.get("/progress", response_model=PatientProgressResponse)
def get_patient_progress(
    pain_days: int = Query(30, description="Number of days of pain history to return"),
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get all data for patient progress tracking screen in a single call.

    Query params:
    - pain_days: Number of days of pain history to return (default 30)

    Returns:
    - Recovery score
    - Current streak
    - This week's progress
    - Week-over-week improvement
    - Weekly chart data
    - Pain history
    """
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
        .first()
    )

    cf = _clinic_filter(clinic_id)

    total_tasks = 0
    completed_tasks = 0
    if plan:
        total_tasks = (
            db.query(func.count(DailyTask.id))
            .filter(
                DailyTask.patient_id == patient.id,
                DailyTask.plan_id == plan.id,
                cf,
            )
            .scalar()
            or 0
        )
        completed_tasks = (
            db.query(func.count(DailyTask.id))
            .filter(
                DailyTask.patient_id == patient.id,
                DailyTask.plan_id == plan.id,
                # Not `completed_at IS NOT NULL`: `skip_task` stamps that column
                # when a patient SKIPS an exercise, so the recovery percentage
                # used to include work that was explicitly not done.
                DailyTask.status.in_(DONE_STATUSES),
                cf,
            )
            .scalar()
            or 0
        )
    recovery_pct = int((completed_tasks / total_tasks * 100)) if total_tasks > 0 else 0
    recovery_score = RecoveryScoreCard(score=recovery_pct, label="recovery")

    today = clinic_today()
    week_start = today - timedelta(days=today.weekday())

    # ONE grouped query for the streak, both week windows and the seven bars.
    # This was 1-per-day for the streak (365 worst case) plus 7 for the chart
    # plus 2 full-row week reads, each loading fifty-column DailyTask rows --
    # `patient_notes` among them, Fernet-decrypted per row -- in order to count
    # them.
    records = day_records(db, patient.id, clinic_id, until=today)
    streak = StreakCard(days=current_streak(records, today=today), label="streak")

    def _window(first: date, last: date) -> tuple[int, int]:
        window = [r for r in records if first <= r.date <= last]
        return sum(r.done for r in window), sum(r.scheduled for r in window)

    this_week_completed, this_week_total = _window(week_start, today)
    this_week = ThisWeekCard(
        completed=this_week_completed,
        total=this_week_total,
        label="this_week",
    )

    last_week_completed, last_week_total = _window(
        week_start - timedelta(days=7), week_start - timedelta(days=1)
    )

    this_week_rate = (this_week_completed / this_week_total * 100) if this_week_total > 0 else 0
    last_week_rate = (last_week_completed / last_week_total * 100) if last_week_total > 0 else 0
    improvement_pct = int(this_week_rate - last_week_rate)
    improvement = ImprovementCard(
        percent=abs(improvement_pct),
        label="improvement",
        is_positive=improvement_pct >= 0,
    )

    daily_data = _get_daily_breakdown(records, today)
    weekly_chart = WeeklyChartData(
        recovery_score=recovery_pct,
        this_week_completed=this_week_completed,
        this_week_total=this_week_total,
        daily_data=daily_data,
    )

    from app.models.daily_log import DailyLog

    pain_start_date = today - timedelta(days=pain_days)
    pain_logs = (
        db.query(DailyLog)
        .filter(
            DailyLog.patient_id == patient.id,
            DailyLog.pain_score.isnot(None),
            DailyLog.log_date >= pain_start_date,
        )
        .order_by(DailyLog.log_date.desc())
        # Was a hardcoded `.limit(30)`, which silently ignored the documented
        # `pain_days` parameter: `?pain_days=90` returned thirty rows. One row
        # per day is the natural ceiling, so the window IS the limit.
        .limit(max(1, pain_days))
        .all()
    )

    pain_history = [
        PainHistoryItem(
            id=row.id,
            date=row.log_date.strftime("%Y-%m-%d") if row.log_date else "",
            pain_level=int(row.pain_score or 0),
            location=row.pain_location,
            notes=row.pain_notes or row.notes,
        )
        for row in pain_logs
    ]

    return PatientProgressResponse(
        recovery_score=recovery_score,
        streak=streak,
        this_week=this_week,
        improvement=improvement,
        weekly_chart=weekly_chart,
        pain_history=pain_history,
        has_pain_data=len(pain_history) > 0,
    )
