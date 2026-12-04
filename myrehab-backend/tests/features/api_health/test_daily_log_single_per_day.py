"""Data-integrity guard: exactly one DailyLog per patient per day.

Every check-in path (daily check-in, symptom report, vitals, task feedback,
"something wrong") get-or-creates the day's DailyLog. Done as a naive
read-then-write that races under concurrent requests and inserts a duplicate
day-row — double-counting the day in pain trends, streaks and history. Fixed with
the uq_daily_logs_patient_log_date unique constraint (root: duplicates impossible)
plus an atomic get-or-create helper (concurrent check-ins converge on one row).

This locks all of it:
  * the unique constraint exists;
  * the DB rejects a second row for the same patient+day;
  * sequential double-submit keeps one row;
  * concurrent check-ins never produce a duplicate and never 5xx.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

# The check-in endpoint stamps log_date via clinic_today() (Asia/Tashkent), NOT
# the server's UTC date. Asserting against clinic_today() made this suite fail
# deterministically for any CI run after 19:00 UTC (past midnight in Tashkent),
# where the endpoint writes tomorrow's clinic-date but the test queried today's
# UTC date. Use the SAME clinic-date basis the endpoint uses.
from app.core.clinic_time import clinic_today

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="daily-log integrity guard requires Postgres",
    ),
]

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "OnePerDay123!"
SLUG = "oneperday"
PATP = "+998956000003"


@pytest.fixture
def patient_id():
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.doctor_patient import DoctorPatient

    db = SessionLocal()

    def user(phone, name, role):
        u = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        u.phone = phone
        u.full_name = name
        db.add(u)
        db.flush()
        return u

    c = Clinic(slug=SLUG, name=SLUG)
    db.add(c)
    db.flush()
    doc = user("+998956000001", "Doc", "doctor")
    db.add(Doctor(user_id=doc.id, is_verified=True))
    db.add(DoctorClinicMembership(doctor_user_id=doc.id, clinic_id=c.id, status="active"))
    pu = user(PATP, "Pat", "patient")
    p = Patient(clinic_id=c.id, user_id=pu.id, enrollment_status="active", diagnosis="dx")
    db.add(p)
    db.flush()
    db.add(DoctorPatient(doctor_id=doc.id, patient_id=p.id, clinic_id=c.id, status="active"))
    db.commit()
    pid = p.id
    db.close()
    return pid


def _login():
    c = TestClient(app)
    r = c.post(
        "/api/auth/login", json={"phone": PATP, "password": PWD}, headers={"X-Clinic-Slug": SLUG}
    )
    assert r.status_code == 200, r.text[:150]
    c.cookies.clear()
    return {"Authorization": f"Bearer {_session_access_token(r)}", "X-Clinic-Slug": SLUG}


def _count(pid):
    v = SessionLocal()
    n = v.execute(
        text("SELECT count(*) FROM daily_logs WHERE patient_id=:p AND log_date=:d"),
        {"p": pid, "d": clinic_today()},
    ).scalar()
    v.close()
    return n


def test_unique_constraint_exists():
    v = SessionLocal()
    got = v.execute(
        text("SELECT 1 FROM pg_constraint WHERE conname='uq_daily_logs_patient_log_date'")
    ).fetchone()
    v.close()
    assert got, "uq_daily_logs_patient_log_date missing — duplicate day-logs are possible"


def test_db_rejects_duplicate_day_row(patient_id):
    # daily_logs.clinic_id is NOT NULL with no default since v1217 (a row is filed under its
    # patient's real clinic, NEW-5); the rows carry the patient's clinic.
    v = SessionLocal()
    v.execute(
        text("INSERT INTO daily_logs (patient_id, clinic_id, log_date, pain_score) "
                 "SELECT :p, clinic_id, :d, 3 FROM patients WHERE id = :p"),
        {"p": patient_id, "d": clinic_today()},
    )
    v.commit()
    with pytest.raises(IntegrityError):
        v.execute(
            text("INSERT INTO daily_logs (patient_id, clinic_id, log_date, pain_score) "
                 "SELECT :p, clinic_id, :d, 5 FROM patients WHERE id = :p"),
            {"p": patient_id, "d": clinic_today()},
        )
        v.commit()
    v.rollback()
    v.close()


def test_sequential_double_checkin_single_row(patient_id):
    h = _login()
    cl = TestClient(app)
    body = {"pain_score": 3, "fatigue_level": "low", "felt_safe": True, "mood_score": 4}
    assert cl.post("/api/checkin/daily", headers=h, json=body).status_code == 200
    assert cl.post("/api/checkin/daily", headers=h, json=body).status_code == 200
    assert _count(patient_id) == 1


def test_concurrent_checkin_no_duplicate_no_5xx(patient_id):
    h = _login()
    body = {"pain_score": 4, "fatigue_level": "medium", "felt_safe": True, "mood_score": 3}

    def fire(_):
        return TestClient(app).post("/api/checkin/daily", headers=h, json=body).status_code

    with ThreadPoolExecutor(max_workers=8) as ex:
        codes = list(ex.map(fire, range(8)))
    assert all(c < 500 for c in codes), f"a concurrent check-in 5xx'd: {codes}"
    assert _count(patient_id) == 1, "concurrent check-ins produced a duplicate day-log"
