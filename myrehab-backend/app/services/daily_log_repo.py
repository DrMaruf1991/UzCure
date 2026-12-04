"""Atomic get-or-create for a patient's daily log.

Every check-in path (daily check-in, symptom report, vitals, task feedback,
"something wrong") needs the single DailyLog row for a patient+day and creates it
if absent. Done naively (SELECT; if none INSERT) that read-then-write races under
concurrent requests and — with the uq_daily_logs_patient_log_date unique
constraint now in place — the loser's INSERT hits the constraint. This helper
isolates the INSERT in a SAVEPOINT and, on the unique violation, re-reads the
row the winning request created, so concurrent check-ins converge on one row
instead of duplicating (pre-constraint) or 500ing (post-constraint).
"""

from __future__ import annotations

from datetime import date as _date

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.daily_log import DailyLog


def get_or_create_daily_log(db: Session, patient_id: int, log_date: _date, **defaults) -> DailyLog:
    log = (
        db.query(DailyLog)
        .filter(DailyLog.patient_id == patient_id, DailyLog.log_date == log_date)
        .first()
    )
    if log is not None:
        return log
    try:
        with db.begin_nested():
            log = DailyLog(patient_id=patient_id, log_date=log_date, **defaults)
            db.add(log)
            db.flush()
        return log
    except IntegrityError:
        # Lost the race: another request inserted the day-row first (blocked on the
        # unique constraint, then this INSERT failed). Re-read the winner's row.
        return (
            db.query(DailyLog)
            .filter(DailyLog.patient_id == patient_id, DailyLog.log_date == log_date)
            .first()
        )


def checkin_submitted(db: Session, patient_id: int, log_date: _date) -> bool:
    """Whether the patient submitted the day's check-in (`POST /api/checkin/daily`).

    Not row existence: an exercise-pain review, an SOS, a vitals reading and a
    symptom report create the day's row too. `mood_score` is written by the
    check-in alone, and the app's check-in form always sends it.
    """
    return (
        db.query(DailyLog)
        .filter(
            DailyLog.patient_id == patient_id,
            DailyLog.log_date == log_date,
            DailyLog.mood_score.isnot(None),
        )
        .first()
        is not None
    )
