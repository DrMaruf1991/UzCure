"""Regression: the doctor/patient "today" task queries are anchored to the CLINIC
timezone (Asia/Tashkent), not the server's UTC date.

Drives the real ``get_today_sessions`` endpoint function against a real DB. It
seeds one task on the clinic's today and one on the clinic's yesterday; the
"today" summary must return exactly the clinic-today task. If the endpoint
reverted to ``date.today()`` this fails under a server TZ where the UTC date and
the Tashkent date differ (run the suite under ``TZ=Etc/GMT+12`` to exercise that).
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.core.clinic_time import clinic_today
from app.db.database import Base, engine, SessionLocal
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from app.models.patient import Patient
from tests.support import ensure_plan_exercise, ensure_referenced_rows

# Postgres-only, and marked so the SQLite gate deselects it.
#
# It builds DailyTask rows, which carry a NOT NULL foreign key to plan_exercises.
# create_all_sqlite_safe omits 25 of the 185 tables — those whose PostgreSQL-only
# column types have no SQLite variant — so on SQLite the referenced table does
# not exist and the assertion could never be checked against it.
pytestmark = pytest.mark.integration
from app.models.rehab_plan import RehabPlan
from app.models.daily_task import DailyTask
from app.api.endpoints.sessions import get_today_sessions


@pytest.fixture()
def db():
    create_all_sqlite_safe(engine, Base)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def test_today_summary_is_clinic_anchored(db):
    today = clinic_today()
    # The test SQLite file persists across runs; purge any prior rows for this
    # sentinel identity so the count is hermetic and deterministic.
    stale = db.query(Patient).filter(Patient.user_id == 9500).all()
    for p in stale:
        db.query(DailyTask).filter(DailyTask.patient_id == p.id).delete()
    db.query(Patient).filter(Patient.user_id == 9500).delete()
    db.flush()

    ensure_referenced_rows(db, clinic_id=1, user_id=9500)
    pat = Patient(user_id=9500, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.flush()
    plan = RehabPlan(patient_id=pat.id, clinic_id=1, status="active", diagnosis="Dx")
    db.add(plan)
    db.flush()
    db.query(DailyTask).filter(DailyTask.patient_id == pat.id).delete()

    # One task on clinic-today, one on clinic-yesterday.
    for offset, name in [(0, "TodayEx"), (-1, "YesterdayEx")]:
        db.add(
            DailyTask(
                patient_id=pat.id,
                plan_id=plan.id,
                plan_exercise_id=ensure_plan_exercise(db, plan_id=plan.id, clinic_id=1),
                clinic_id=1,
                scheduled_date=today + timedelta(days=offset),
                exercise_name=name,
                status="pending",
            )
        )
    db.commit()

    result = get_today_sessions(current_user=SimpleNamespace(id=9500), db=db)

    # The summary is for the CLINIC's today and contains only the clinic-today task.
    assert result["date"] == today.isoformat()
    assert result["total_tasks"] == 1
    names = [t["exercise_name"] for t in result["tasks"]]
    assert names == ["TodayEx"]
    assert "YesterdayEx" not in names
