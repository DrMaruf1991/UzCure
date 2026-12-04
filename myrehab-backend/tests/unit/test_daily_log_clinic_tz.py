"""Regression: a DailyLog's date is the CLINIC calendar day, not the server UTC day.

Patient check-ins/vitals/symptoms date their DailyLog by log_date. If that is the
server's UTC date, a patient checking in between 00:00 and 05:00 Tashkent has the
entry filed under the previous day (and the once-per-day unique constraint rolls
over at 05:00 local, not midnight). This pins the model column default to
clinic_today(); run the suite under TZ=Etc/GMT+12 to exercise the divergence.
"""

import pytest

from app.core.clinic_time import clinic_today
from app.db.database import Base, engine, SessionLocal
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from app.models.patient import Patient
from app.models.daily_log import DailyLog


@pytest.fixture()
def db():
    create_all_sqlite_safe(engine, Base)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def test_daily_log_default_date_is_clinic_today(db):
    # Hermetic: purge any prior sentinel rows (the SQLite file persists across runs).
    stale = db.query(Patient).filter(Patient.user_id == 9600).all()
    for p in stale:
        db.query(DailyLog).filter(DailyLog.patient_id == p.id).delete()
    db.query(Patient).filter(Patient.user_id == 9600).delete()
    db.flush()

    # patients.clinic_id and patients.user_id are real foreign keys; SQLite let
    # this row name a clinic and a user that do not exist, Postgres does not.
    from tests.support import ensure_referenced_rows

    ensure_referenced_rows(db, clinic_id=1, user_id=9600, role="patient")
    pat = Patient(user_id=9600, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.flush()

    # Create WITHOUT an explicit log_date so the column default fires.
    log = DailyLog(patient_id=pat.id)
    db.add(log)
    db.flush()

    assert log.log_date == clinic_today()
