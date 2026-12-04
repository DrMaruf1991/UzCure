"""What the patient actually did, one row per scheduled day.

Three surfaces answered "what is my streak?" and all three disagreed:

  * ``patient_progress_tracking._calculate_streak`` — the Natija screen — walked
    backwards ONE QUERY PER DAY and BROKE on a rest day, a day the plan
    scheduled nothing, underneath a card whose own caption reads "Rest days do
    not reduce your progress".
  * ``TaskSchedulerService.get_patient_streak`` (``/api/dashboard/streak``)
    walked past rest days, started counting at yesterday, and carried no clinic
    filter at all.
  * ``RehabProgress.current_streak`` is a stored counter that only moves when
    the patient calls ``POST /api/patients/complete-day``.

Measured on one patient with ninety perfect days and a single rest day five
days ago, the first two returned 5 and 88 in the same second.

This module is the one answer, read in ONE grouped query instead of one query
per day. ``RehabProgress`` keeps its own counter: it is written by an explicit
patient action and feeds the dose/adherence logic, which is a different
question from "how many days in a row did the plan get done".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final, Optional, Sequence

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.core.clinic_time import clinic_today
from app.models.daily_task import DailyTask

# A task the patient PERFORMED.
#
# NOT ``completed_at IS NOT NULL``, which is the test the Natija screen used:
# ``task_service.skip_task`` stamps ``completed_at`` when a patient SKIPS an
# exercise, so that test counts a skipped day as a done one and pays out a
# streak for work nobody did.
#
# ``flagged`` counts because the exercise WAS performed — the flag is what
# performing it triggered, and a safety flag is not a missed session.
DONE_STATUSES: Final[tuple[str, ...]] = ("completed", "flagged")

# Two years back. A streak longer than this is not a number a patient screen
# has to be exact about, and the cap keeps one screen read off an unbounded
# scan of a table that only grows.
# ponytail: fixed horizon; make it the plan start date if plans outlive it.
HORIZON_DAYS: Final[int] = 730


@dataclass(frozen=True)
class DayRecord:
    """One day the plan scheduled work, and how much of it got done."""

    date: date
    scheduled: int
    done: int

    @property
    def complete(self) -> bool:
        return self.scheduled > 0 and self.done >= self.scheduled


def day_records(
    db: Session,
    patient_id: int,
    clinic_id: int,
    *,
    until: Optional[date] = None,
    since: Optional[date] = None,
) -> list[DayRecord]:
    """Every day the plan scheduled work, newest first, in one query.

    Days the plan scheduled NOTHING are simply absent from the result, which is
    what makes a rest day invisible to the streak rather than fatal to it.

    Future rows are excluded. Task generation runs nightly, so a day that has
    not happened yet must never count as a session the patient missed.
    """
    until = until or clinic_today()
    # The horizon is a ceiling, not a default: a caller passing a plan start
    # from four years ago must still not scan four years of rows.
    floor = until - timedelta(days=HORIZON_DAYS)
    since = max(since, floor) if since is not None else floor
    rows = (
        db.query(
            DailyTask.scheduled_date,
            func.count(DailyTask.id),
            func.sum(case((DailyTask.status.in_(DONE_STATUSES), 1), else_=0)),
        )
        .filter(
            DailyTask.patient_id == patient_id,
            # Strict tenancy, matching `patient_progress_tracking._clinic_filter`.
            # `/api/dashboard/streak` had no clinic filter at all, so a patient
            # enrolled at two clinics had both clinics' work in one streak.
            DailyTask.clinic_id == clinic_id,
            DailyTask.scheduled_date >= since,
            DailyTask.scheduled_date <= until,
        )
        .group_by(DailyTask.scheduled_date)
        .order_by(DailyTask.scheduled_date.desc())
        .all()
    )
    return [
        DayRecord(date=day, scheduled=int(scheduled or 0), done=int(done or 0))
        for day, scheduled, done in rows
    ]


def current_streak(records: Sequence[DayRecord], *, today: Optional[date] = None) -> int:
    """Consecutive scheduled days completed, counting back from today.

    A rest day neither breaks the streak nor adds to it — it is not in
    ``records`` at all. Today does not break it either: at nine in the morning
    the patient has not failed, they have not started. Only a PAST day with
    unfinished work ends the run.

    ``records`` must be newest-first, which is what ``day_records`` returns.
    """
    today = today or clinic_today()
    streak = 0
    for record in records:
        if record.complete:
            streak += 1
            continue
        if record.date >= today:
            continue  # still in progress
        break
    return streak


def sessions_done(records: Sequence[DayRecord]) -> tuple[int, int]:
    """(days completed, days the plan scheduled) — the "46 / 52" card.

    The denominator is days SCHEDULED SO FAR, not the plan's lifetime total:
    daily tasks are generated nightly, so the rows for a day in the future do
    not exist yet and cannot be counted. "Since you started" is exactly what
    this pair means, bounded by `HORIZON_DAYS`.
    """
    return sum(1 for record in records if record.complete), len(records)
