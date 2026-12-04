"""N+1 regression guard for the global notification cron jobs.

daily_task_reminder_job and adherence_nudge_job iterate patients-with-tasks and
previously issued per-patient DB lookups (Patient / completed-count / active-plan)
-> query count scaled with patient count. They were batched to a constant number
of queries. notify_async is stubbed so only the job's OWN DB work is counted (the
per-patient notification send is inherent, not the N+1 target).

Requires Postgres; skips on SQLite.
"""
import asyncio
import os
from datetime import date, timedelta

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="N+1 job gate requires Postgres",
    ),
]

from sqlalchemy import event

from app.db.database import SessionLocal, engine

_TOLERANCE = 3  # constant per-request overhead that does not scale with N


def _seed(n):
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.patient import Patient
    from app.models.rehab_plan import RehabPlan
    from app.models.plan_exercise import PlanExercise
    from app.models.daily_task import DailyTask

    db = SessionLocal()
    today = date.today()
    yesterday = today - timedelta(days=1)
    c = db.query(Clinic).filter_by(slug="np_jobs").first()
    if not c:
        c = Clinic(slug="np_jobs", name="np_jobs")
        db.add(c)
        db.flush()
    existing = db.query(Patient).filter_by(clinic_id=c.id).count()
    for i in range(existing, n):
        phone = f"+998{10_000_000 + 1000 + i:09d}"
        u = User(role="patient", is_active=True)
        u.phone = phone
        u.full_name = f"P{i}"
        db.add(u)
        db.flush()
        p = Patient(clinic_id=c.id, user_id=u.id, enrollment_status="active", diagnosis="dx")
        db.add(p)
        db.flush()
        plan = RehabPlan(patient_id=p.id, clinic_id=c.id, version_number=1, diagnosis="dx",
                         status="active")
        db.add(plan)
        db.flush()
        ex = PlanExercise(plan_id=plan.id, exercise_name="E", exercise_id="ex-001")
        db.add(ex)
        db.flush()
        for d in (today, yesterday):
            db.add(DailyTask(patient_id=p.id, plan_id=plan.id, plan_exercise_id=ex.id,
                             scheduled_date=d, status="pending", clinic_id=c.id, exercise_name="E"))
    db.commit()
    db.close()


def _count_job_sql(job):
    counter = {"n": 0}

    def _listen(conn, cursor, statement, params, context, executemany):
        counter["n"] += 1

    event.listen(engine, "after_cursor_execute", _listen)
    try:
        # asyncio.run owns a fresh loop — the deprecated
        # get_event_loop().run_until_complete raises "There is no current event
        # loop" in a sync test once a prior pytest-asyncio test closed the loop.
        asyncio.run(job())
    finally:
        event.remove(engine, "after_cursor_execute", _listen)
    return counter["n"]


@pytest.mark.parametrize("job_name", ["daily_task_reminder_job", "adherence_nudge_job"])
def test_notification_job_query_count_is_constant_in_n(job_name, monkeypatch):
    from app.services import notification_jobs as nj

    async def _fake_notify(db, notif_type, patient_id=None, **kw):
        return None

    monkeypatch.setattr(nj, "notify_async", _fake_notify)
    job = getattr(nj, job_name)

    _seed(4)
    n_small = _count_job_sql(job)
    _seed(20)
    n_large = _count_job_sql(job)

    assert n_large <= n_small + _TOLERANCE, (
        f"N+1 regression in {job_name}: DB statements grew from {n_small} (4 patients) "
        f"to {n_large} (20 patients). The job must issue a constant number of queries "
        f"regardless of patient count — a per-patient query was reintroduced."
    )
