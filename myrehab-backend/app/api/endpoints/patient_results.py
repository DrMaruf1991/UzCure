"""The patient's "Natija" screen — one call, the whole page.

Four cards and a header, and before this endpoint the screen cost 380 SQL
statements and still could not be drawn:

  * SINCE 14 JULY · 34 DAYS. `patients.enrolled_at` is exposed by the admin and
    clinic-admin routes and by nothing a patient can call.
  * PAIN OVER 4 WEEKS. `GET /api/patient/progress` returns up to thirty RAW
    daily rows — each one carrying the patient's decrypted `pain_notes` and
    `notes` — so that the client can bucket them into the five numbers the
    chart plots. Its `pain_days` parameter is documented and ignored: the query
    is capped at `.limit(30)` regardless.
  * STREAK. It existed, it cost one query per day, and it BROKE on a rest day
    directly under a caption reading "Rest days do not reduce your progress".
    See `app/services/adherence.py`, which now answers this once for every
    surface that asks.
  * SESSIONS 46 / 52. Both numbers were computed and then divided away —
    `recovery_score` returns only the percentage.

Same one-request-per-screen shape as `/api/patient/care-team` and
`/api/patient/my-disease`, and it shares `recovery_start_date` with the latter
so "Since 14 July" here and "Day 34" there can never drift apart.

NO CLINICAL VERDICT IS RETURNED. The design's green banner ("Your pain is going
down", the IMPROVING badge) is an interpretation of a pain trend, and this
codebase removes those deliberately and everywhere: `SafetyMonitor
.analyze_pain_trend` returns `clinician_config_required`, `DailyLog
.classify_flare` returns `(None, None)`, `get_recommended_action` returns "no
clinician-approved automated action is configured". So this endpoint returns
the patient's own numbers and a neutral `direction` KEY, and the app writes the
sentence — the same rule `patient_teach_back` states, and the same shape as
`personalization.basis` on `/api/patient/my-disease`.

"Dr. M. Salokhiddinov has seen this" is likewise narrowed to what is true.
`DailyTask.clinician_reviewed_at` is written in exactly one place — a doctor
dispositioning a RED-FLAGGED task — so `clinician_review` carries
`scope="safety_flag"` and is null for the patient whose recovery was calm.
There is no chart-view audit in this database; a general "your doctor has
looked at your progress" cannot be served without inventing it.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_user_id_as_int, require_patient

# One derivation of "when did recovery start", shared with the MyDisease screen
# that prints the same date as a day number.
from app.api.endpoints.patient_education import get_patient_context_plan
from app.api.endpoints.patient_my_disease import _clinic_date, recovery_start_date
from app.core.clinic_time import clinic_today
from app.core.encryption import safe_text
from app.db.database import get_db
from app.models.daily_log import DailyLog
from app.models.daily_task import DailyTask
from app.models.patient import Patient
from app.models.user import User
from app.services.adherence import current_streak, day_records, sessions_done

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/patient", tags=["Patient App"])

# The chart plots four whole weeks plus the running one.
_PAIN_WEEKS = 5

# Self-reported pain is a 0-10 numeric rating scale everywhere it is collected
# (`DailyLog.pain_score`, `stop_if_pain_exceeds`, `max_pain_threshold`).
_PAIN_SCALE_MAX = 10

# A whole point on that scale before a direction is claimed at all. Same
# deadband `/api/outcomes/...` applies to clinician-administered pain
# assessments; a second, looser threshold here is how one screen would call
# "improving" what another calls "stable".
_PAIN_DEADBAND = 1.0

_DIRECTION_DOWN = "down"
_DIRECTION_UP = "up"
_DIRECTION_SAME = "same"

_STATE_COMPLETE = "complete"
_STATE_PARTIAL = "partial"
_STATE_MISSED = "missed"
_STATE_REST = "rest"
_STATE_FUTURE = "future"


class ResultsSince(BaseModel):
    """The header: "Since 14 July · 34 days"."""

    start_date: Optional[date] = None
    days: Optional[int] = None


class PainWeek(BaseModel):
    """One plotted point. `score` is the mean of what the patient reported."""

    week_start: date
    score: float
    days_logged: int


class ResultsPain(BaseModel):
    """The chart, oldest week first. No verdict — see the module docstring."""

    weeks: List[PainWeek]
    scale_max: int = _PAIN_SCALE_MAX
    baseline: Optional[float] = None
    latest: Optional[float] = None
    # "down" | "up" | "same" | null. Arithmetic on the patient's own numbers,
    # not a clinical judgement: the app renders the words.
    direction: Optional[str] = None


class ResultsStreak(BaseModel):
    days: int


class ResultsSessions(BaseModel):
    """ "46 / 52". `scheduled` is days scheduled SO FAR — see `sessions_done`."""

    completed: int
    scheduled: int


class ResultsDay(BaseModel):
    """One bar in "This week"."""

    date: date
    weekday: int  # 0 = Monday, as in `/api/patient/progress`
    scheduled: int
    done: int
    # complete | partial | missed | rest | future
    state: str
    is_today: bool


class ClinicianReview(BaseModel):
    """A doctor's explicit disposition of a safety flag. Nothing broader."""

    reviewed_on: date
    doctor_name: Optional[str] = None
    scope: str = "safety_flag"


class ResultsResponse(BaseModel):
    since: ResultsSince
    pain: ResultsPain
    streak: ResultsStreak
    sessions: ResultsSessions
    this_week: List[ResultsDay]
    clinician_review: Optional[ClinicianReview] = None


def _resolve_patient(db: Session, user_id: int, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found")
    return patient


def _pain_weeks(db: Session, patient_id: int, today: date) -> ResultsPain:
    """Weekly means of the patient's own pain scores, oldest week first.

    Only two integer columns are selected, so nothing here loads a `DailyLog`
    entity and nothing decrypts `pain_notes` or `notes` — the chart needs five
    numbers, not the patient's diary. At most five weeks of rows come back and
    the bucketing happens in Python, because `date_trunc` is PostgreSQL-only
    and the test suite runs on SQLite.
    """
    this_week_start = today - timedelta(days=today.weekday())
    first_week_start = this_week_start - timedelta(weeks=_PAIN_WEEKS - 1)

    rows = (
        db.query(DailyLog.log_date, DailyLog.pain_score)
        .filter(
            DailyLog.patient_id == patient_id,
            DailyLog.pain_score.isnot(None),
            DailyLog.log_date >= first_week_start,
            DailyLog.log_date <= today,
        )
        .all()
    )

    buckets: dict[date, list[int]] = {}
    for log_date, score in rows:
        if log_date is None:
            continue
        buckets.setdefault(log_date - timedelta(days=log_date.weekday()), []).append(int(score))

    weeks = [
        PainWeek(
            week_start=start,
            score=round(sum(scores) / len(scores), 1),
            days_logged=len(scores),
        )
        # Weeks the patient logged nothing are OMITTED, not zero-filled: a zero
        # on a pain chart reads as "no pain at all", which is the opposite of
        # "did not report".
        for start, scores in sorted(buckets.items())
    ]

    if len(weeks) < 2:
        return ResultsPain(
            weeks=weeks,
            baseline=weeks[0].score if weeks else None,
            latest=weeks[-1].score if weeks else None,
            direction=None,
        )

    baseline, latest = weeks[0].score, weeks[-1].score
    change = latest - baseline
    if change < -_PAIN_DEADBAND:
        direction = _DIRECTION_DOWN
    elif change > _PAIN_DEADBAND:
        direction = _DIRECTION_UP
    else:
        direction = _DIRECTION_SAME
    return ResultsPain(weeks=weeks, baseline=baseline, latest=latest, direction=direction)


def _this_week(records, today: date) -> List[ResultsDay]:
    """Seven bars, Monday to Sunday, from the records already in memory."""
    by_date = {record.date: record for record in records}
    week_start = today - timedelta(days=today.weekday())
    days: List[ResultsDay] = []
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        record = by_date.get(day)
        if day > today:
            state = _STATE_FUTURE
        elif record is None:
            # No row means the plan scheduled nothing. For a past day that is a
            # rest day; a future day has no rows yet either, which is why the
            # future branch is tested first.
            state = _STATE_REST
        elif record.complete:
            state = _STATE_COMPLETE
        elif record.done > 0:
            state = _STATE_PARTIAL
        else:
            state = _STATE_MISSED
        days.append(
            ResultsDay(
                date=day,
                weekday=day.weekday(),
                scheduled=record.scheduled if record else 0,
                done=record.done if record else 0,
                state=state,
                is_today=day == today,
            )
        )
    return days


def _clinician_review(db: Session, patient_id: int, clinic_id: int) -> Optional[ClinicianReview]:
    """The doctor's latest safety-flag disposition, or nothing.

    Mirrors `plan_slicer._latest_safety_review`. `doctor_workload` writes these
    columns only for a task with `red_flag_triggered`, so this is never
    evidence that anyone read the pain chart.
    """
    row = (
        db.query(DailyTask.clinician_reviewed_at, DailyTask.clinician_reviewed_by)
        .filter(
            DailyTask.patient_id == patient_id,
            DailyTask.clinic_id == clinic_id,
            DailyTask.clinician_reviewed_at.isnot(None),
            DailyTask.clinician_review_disposition.isnot(None),
        )
        .order_by(DailyTask.clinician_reviewed_at.desc())
        .first()
    )
    if row is None or row[0] is None:
        return None
    reviewed_at, doctor_user_id = row
    name = None
    if doctor_user_id is not None:
        doctor = db.query(User).filter(User.id == doctor_user_id).first()
        if doctor is not None:
            # `full_name` is an encrypted column behind a property; a rotated
            # key must cost the name, not the screen.
            name = safe_text(doctor, "full_name", "") or None
    # The clinic's calendar day, not the container's: a review stamped at
    # 20:00 UTC happened on the following morning in Tashkent.
    return ClinicianReview(reviewed_on=_clinic_date(reviewed_at), doctor_name=name)


@router.get("/results", response_model=ResultsResponse)
def get_results(
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Everything on the Natija screen, read-only, in five queries."""
    patient = _resolve_patient(db, get_user_id_as_int(current_user), clinic_id)
    plan = get_patient_context_plan(db, patient.id, clinic_id)
    today = clinic_today()

    start = recovery_start_date(db, patient, plan)
    since = ResultsSince(
        start_date=start,
        # Day 1 is the start date itself, exactly as `/api/patient/my-disease`
        # counts it, so the two screens print the same number.
        days=max(1, (today - start).days + 1) if start else None,
    )

    # One grouped query. Everything below reads it in memory: the streak, the
    # session counts and the seven bars all describe the same days.
    #
    # Deliberately NOT bounded by `start`. `enrolled_at` can be stamped after
    # the work it describes -- a migrated patient, a progress row written late
    # -- and truncating there would hide sessions the patient actually did.
    # The two-year horizon in `day_records` is the only bound.
    records = day_records(db, patient.id, clinic_id, until=today)
    completed, scheduled = sessions_done(records)

    return ResultsResponse(
        since=since,
        pain=_pain_weeks(db, patient.id, today),
        streak=ResultsStreak(days=current_streak(records, today=today)),
        sessions=ResultsSessions(completed=completed, scheduled=scheduled),
        this_week=_this_week(records, today),
        clinician_review=_clinician_review(db, patient.id, clinic_id),
    )
