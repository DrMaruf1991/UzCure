"""R2: once a revised plan is delivered, the plan it replaced is history, never work.

Root (proven by the reproduction below, 2026-10-06, host 6a240767 + v2):
- plan_writer._mark_delivered_sync superseded the prior plan by flipping only
  `is_current_version` and deleting its future pending tasks; the replaced row kept
  status 'active' (or 'delivered').
- task_service.generate_tasks_for_patient_date chose "the approved plan with
  status 'active'" with no current-version predicate, so GET /api/tasks/today
  re-created the deleted tasks of the replaced plan and returned them instead of the
  revision's.
- task_service._require_task_execution_allowed checked the task's plan status only,
  so POST /api/tasks/{id}/start and /complete executed them.

Fix: app.services.patient_plan_access.current_plans is the one authority for "the
patient's current plan in a given set of statuses" (current version, approved, the
patient, optionally the clinic); every patient-facing selector reads through it
(tests/integration/test_every_plan_status_selector_is_classified.py is the guard), and
delivery sets the replaced plan to 'expired' (PlanStatus.EXPIRED, a TRANSITIONS
target of approved/delivered/active/paused) in the delivery transaction.

The delivery half needs PostgreSQL (the delivery takes pg_advisory_xact_lock); the
rows-as-left-before-the-fix half runs on any dialect, because staging already holds
replaced plans still marked 'active'. Runs only where the host services exist: the
tree host-integration/assemble.sh builds. In the v2 tree it is skipped.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

pytest.importorskip("app.api.endpoints.tasks", reason="host services absent: run in the assembled tree")
pytest.importorskip("app.services.task_service")

from fastapi.testclient import TestClient  # noqa: E402

from app.db.database import SessionLocal  # noqa: E402
from app.models.clinic import Clinic  # noqa: E402
from app.models.daily_task import DailyTask  # noqa: E402
from app.models.patient import Patient  # noqa: E402
from app.models.plan_exercise import PlanExercise  # noqa: E402
from app.models.rehab_phase import RehabPhase  # noqa: E402
from app.models.rehab_plan import RehabPlan  # noqa: E402
from app.models.user import User  # noqa: E402

_PG = "postgresql" in (os.environ.get("DATABASE_URL") or "")
_CID, _DID, _PUID, _PID = 95061, 95061, 95062, 95061
# The clinic day is the `clinic_day` fixture (tests/conftest.py), read when each test runs: a
# module-level clinic_today() is read at collection, and a midnight between collection and the run
# made these tasks yesterday's (refused 409 for the day, not for the plan) in the 2026-10-08 gate.


@pytest.fixture
def db():
    s = SessionLocal()
    s.add(Clinic(id=_CID, name="R2", slug="r2-superseded"))
    s.add(User(id=_DID, role="doctor", is_active=True, phone_verified=True))
    s.add(User(id=_PUID, role="patient", is_active=True, phone_verified=True))
    s.flush()
    s.add(Patient(id=_PID, clinic_id=_CID, user_id=_PUID))
    s.commit()
    try:
        yield s
    finally:
        s.rollback()
        for model in (DailyTask, PlanExercise, RehabPhase):
            s.query(model).filter(model.clinic_id == _CID).delete(synchronize_session=False)
        s.query(RehabPlan).filter(RehabPlan.patient_id == _PID).delete(synchronize_session=False)
        s.query(Patient).filter(Patient.id == _PID).delete()
        s.query(User).filter(User.id.in_([_DID, _PUID])).delete(synchronize_session=False)
        s.query(Clinic).filter(Clinic.id == _CID).delete()
        s.commit()
        s.close()


@pytest.fixture
def patient_client(db):
    from app.api.deps import get_current_clinic_id, get_current_user
    from app.db.database import get_db
    from app.main import app

    def _db():
        yield db

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=_PUID, role="patient")
    app.dependency_overrides[get_current_clinic_id] = lambda: _CID
    app.dependency_overrides[get_db] = _db
    try:
        yield TestClient(app)
    finally:
        for dep in (get_current_user, get_current_clinic_id, get_db):
            app.dependency_overrides.pop(dep, None)


def _plan(db, name: str, *, status: str, current: bool, version: float) -> RehabPlan:
    now = datetime.now(timezone.utc)
    plan = RehabPlan(
        clinic_id=_CID,
        patient_id=_PID,
        doctor_id=_DID,
        diagnosis="knee",
        status=status,
        is_approved=True,
        approved_at=now,
        is_current_version=current,
        version_number=version,
        planned_start_date=now,
        delivered_at=now if status in ("delivered", "active") else None,
    )
    db.add(plan)
    db.flush()
    db.add(RehabPhase(plan_id=plan.id, clinic_id=_CID, phase_number=1, phase_name="P1", expected_duration_days=14))
    db.add(
        PlanExercise(
            plan_id=plan.id,
            clinic_id=_CID,
            phase_number=1,
            exercise_id=f"r2-{name}",
            exercise_name=name,
            sets=2,
            reps=5,
            days_per_week=7,
            frequency="daily",
            is_active=True,
        )
    )
    db.commit()
    return plan


def _task(db, plan: RehabPlan, day, status: str = "pending") -> DailyTask:
    exercise = db.query(PlanExercise).filter(PlanExercise.plan_id == plan.id).one()
    task = DailyTask(
        patient_id=_PID,
        clinic_id=_CID,
        plan_id=plan.id,
        plan_exercise_id=exercise.id,
        scheduled_date=day,
        exercise_name=exercise.exercise_name,
        prescribed_sets=2,
        prescribed_reps=5,
        status=status,
    )
    db.add(task)
    db.commit()
    return task


def _assert_only_the_revision_is_work(db, client, old: RehabPlan, new: RehabPlan, day) -> None:
    """The user-facing contract, over HTTP: Today lists the revision; the replaced plan's
    task (an id a client may still hold) is refused for start and for complete."""
    _assert_today_is_the_revision(db, client, old, new, day)
    _assert_the_old_task_is_refused(db, client, old, day)
    own = db.query(DailyTask).filter(DailyTask.plan_id == new.id, DailyTask.scheduled_date == day).first()
    assert client.post(f"/api/tasks/{own.id}/start", json={}).status_code == 200, "the revision is executable"


def _assert_today_is_the_revision(db, client, old: RehabPlan, new: RehabPlan, day) -> None:
    today = client.get("/api/tasks/today")
    assert today.status_code == 200, today.text
    plan_ids = {db.get(DailyTask, t["id"]).plan_id for t in today.json()["tasks"]}
    assert plan_ids == {new.id}, f"Today served plans {plan_ids}; only the revision {new.id} is current"
    recreated = (
        db.query(DailyTask)
        .filter(DailyTask.plan_id == old.id, DailyTask.scheduled_date == day, DailyTask.status == "pending")
        .count()
    )
    assert recreated == 0, "the replaced plan's tasks were re-created"


def _assert_the_old_task_is_refused(db, client, old: RehabPlan, day) -> None:
    stale = _task(db, old, day)
    started = client.post(f"/api/tasks/{stale.id}/start", json={})
    assert started.status_code == 409, started.text
    done = client.post(f"/api/tasks/{stale.id}/complete", json={"completed_sets": 2, "completed_reps": 5})
    assert done.status_code == 409, done.text
    # Refused for the PLAN, not for the day: a task built on a stale date is also refused (409, "Only a
    # task scheduled for today can be executed."), which would pass this test for the wrong reason.
    for refused in (started, done):
        assert refused.json()["error"]["message"] == "The rehabilitation plan is not active for execution.", refused.text
    db.expire_all()
    assert db.get(DailyTask, stale.id).status == "pending"


def _legacy_rows(db, day):
    """Staging state today: the replaced plan is not current but still 'active'."""
    old = _plan(db, "old-squat", status="active", current=False, version=1.0)
    new = _plan(db, "new-bridge", status="delivered", current=True, version=1.1)
    _task(db, new, day)  # delivery materialised the revision's day
    return old, new


def test_today_serves_the_revision_not_the_replaced_plan(db, patient_client, clinic_day):
    old, new = _legacy_rows(db, clinic_day)
    _assert_today_is_the_revision(db, patient_client, old, new, clinic_day)


def test_a_replaced_plans_task_cannot_be_started_or_completed(db, patient_client, clinic_day):
    old, new = _legacy_rows(db, clinic_day)
    _assert_the_old_task_is_refused(db, patient_client, old, clinic_day)


def test_the_revision_stays_executable(db, patient_client, clinic_day):
    old, new = _legacy_rows(db, clinic_day)
    _assert_only_the_revision_is_work(db, patient_client, old, new, clinic_day)


def test_the_authority_answers_the_current_plan_only(db):
    from app.services.current_plan import current_plans

    old = _plan(db, "old-squat", status="active", current=False, version=1.0)
    new = _plan(db, "new-bridge", status="delivered", current=True, version=1.1)
    assert [p.id for p in current_plans(db, patient_id=_PID).all()] == [new.id]
    assert [p.id for p in current_plans(db, patient_id=_PID, clinic_id=_CID).all()] == [new.id]
    assert current_plans(db, patient_id=_PID, statuses=("active",)).all() == []
    assert old.id not in [p.id for p in current_plans(db, patient_id=_PID, statuses=("active", "delivered")).all()]


@pytest.mark.skipif(not _PG, reason="delivery takes pg_advisory_xact_lock: PostgreSQL only")
def test_delivering_a_revision_retires_the_replaced_plan(db, patient_client, clinic_day):
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
    from app.services.patient_plan_access import patient_readable_plans
    from app.services.task_service import complete_task, start_task

    old = _plan(db, "old-squat", status="approved", current=False, version=1.0)
    SqlPlanWriter(db)._mark_delivered_sync(plan_id=old.id, clinic_id=_CID, doctor_id=_DID)
    db.expire_all()
    old = db.get(RehabPlan, old.id)
    assert old.transition_to("active", actor_id=_DID) is not False
    db.commit()
    # History the patient made on the first plan.
    done = db.query(DailyTask).filter(DailyTask.plan_id == old.id, DailyTask.scheduled_date == clinic_day).first()
    assert done is not None, "delivery materialised the first plan's tasks"
    start_task(db, done.id, _PID)
    complete_task(db, done.id, _PID, completed_sets=2, completed_reps=5)

    new = _plan(db, "new-bridge", status="approved", current=False, version=1.1)
    SqlPlanWriter(db)._mark_delivered_sync(plan_id=new.id, clinic_id=_CID, doctor_id=_DID)
    db.expire_all()
    old, new = db.get(RehabPlan, old.id), db.get(RehabPlan, new.id)
    assert (new.status, new.is_current_version) == ("delivered", True)
    assert (old.status, old.is_current_version) == ("expired", False), "the replaced plan stays executable"
    assert new.parent_plan_id == old.id

    _assert_only_the_revision_is_work(db, patient_client, old, new, clinic_day)

    # History is preserved: the completed task, the row, and the patient's read of it.
    assert db.get(DailyTask, done.id).status == "completed"
    assert old.id in [p.id for p in patient_readable_plans(db, patient_id=_PID, clinic_id=_CID).all()]
    read = patient_client.get(f"/api/plans/my/current?plan_id={old.id}")
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["plan"] is not None, body
    assert body["plan"]["is_current_version"] is False and body["plan"]["superseded_by_plan_id"] == new.id
