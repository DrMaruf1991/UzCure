"""A delivered plan becomes ACTIVE on the start date the patient chose (owner decision, 2026-10-01).

The readiness review is removed: no patient readiness form, no doctor readiness
decision, no doctor step between a delivered plan and the patient. The patient
still acknowledges the plan and chooses a start date in the doctor's window. The
plan then becomes active at once when the chosen date is today, or when that date
arrives through the scheduler's periodic job; the doctor's activation route stays
(mobile contract) without the readiness requirement. Every path writes the same
`plan_activation` audit entry and builds the same executable task schedule.

Executed against a real database (SQLite, the tables these routes touch); only
the task scheduler's two calls are recorded instead of run, because their
content is the scheduler's own tests' subject.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.clinic_time import clinic_today
from app.models.ai_audit_log import AIAuditLog
from app.models.patient import Patient
from app.models.plan_delivery_confirmation import PlanDeliveryConfirmation
from app.models.rehab_plan import RehabPlan
from app.services.task_scheduler import TaskSchedulerService

_CLINIC = 3
_USER = 501
_DOCTOR = 9


@pytest.fixture
def db():
    import app.models  # noqa: F401  (every table the patient rows load eagerly)
    from app.db.database import Base
    from tests.conftest_sqlite_helper import create_all_sqlite_safe

    engine = create_engine("sqlite://")
    create_all_sqlite_safe(engine, Base)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def schedule(monkeypatch):
    calls: list[tuple] = []

    def retire(self, *, patient_id, keep_plan_id):
        calls.append(("retire", patient_id, keep_plan_id))
        return 0

    def generate(self, plan_id, *, commit=True):
        calls.append(("generate", plan_id, commit))
        return {"plan_id": plan_id, "tasks_created": 3}

    monkeypatch.setattr(TaskSchedulerService, "retire_superseded_pending_tasks", retire)
    monkeypatch.setattr(TaskSchedulerService, "generate_on_approval", generate)
    return calls


def _day(date_value) -> datetime:
    return datetime(date_value.year, date_value.month, date_value.day)


def _delivered(db, *, chosen=None, acknowledged=True, user_id=_USER):
    patient = Patient(user_id=user_id, clinic_id=_CLINIC)
    db.add(patient)
    db.flush()
    plan = RehabPlan(
        patient_id=patient.id,
        doctor_id=_DOCTOR,
        clinic_id=_CLINIC,
        diagnosis="Knee osteoarthritis",
        status="delivered",
        is_approved=True,
        is_current_version=True,
        version_number=1.0,
        output_language="en",
        delivered_at=datetime.now(timezone.utc) - timedelta(days=1),
        earliest_start_days=0,
        latest_start_days=14,
        planned_start_date=chosen,
        original_start_date=chosen,
        readiness_check_completed=False,
        readiness_check_passed=False,
    )
    db.add(plan)
    db.flush()
    if acknowledged:
        db.add(
            PlanDeliveryConfirmation(
                plan_id=plan.id,
                patient_id=patient.id,
                clinic_id=_CLINIC,
                acknowledged_at=datetime.now(timezone.utc),
            )
        )
    db.commit()
    return patient, plan


def _activations(db, plan_id: int) -> list[AIAuditLog]:
    return (
        db.query(AIAuditLog)
        .filter(AIAuditLog.action_type == "plan_activation")
        .filter(AIAuditLog.input_summary.like(f"Plan {plan_id} %"))
        .all()
    )


def _choose(db, plan, when):
    from app.api.endpoints import plans as plans_mod

    return plans_mod.set_start_date(
        plan_id=plan.id,
        req=plans_mod.SetStartDateRequest(start_date=when.isoformat()),
        token_data=SimpleNamespace(id=_USER),
        db=db,
        clinic_id=_CLINIC,
    )


def test_choosing_today_activates_the_plan_at_once_with_no_doctor_step(db, schedule):
    _, plan = _delivered(db)

    response = _choose(db, plan, clinic_today())

    assert response["activated"] is True
    assert response["plan_status"] == "active"
    db.refresh(plan)
    assert plan.status == "active" and plan.actual_start_date is not None
    assert plan.readiness_check_passed is False  # nobody reviewed readiness
    [entry] = _activations(db, plan.id)
    assert entry.user_id == _USER and entry.doctor_id is None
    assert ("retire", plan.patient_id, plan.id) in schedule
    assert ("generate", plan.id, False) in schedule


def test_a_date_chosen_ahead_activates_when_it_arrives(db, schedule):
    from app.services.plan_activation import activate_due_plans

    _, plan = _delivered(db)
    tomorrow = clinic_today() + timedelta(days=1)

    response = _choose(db, plan, tomorrow)

    assert response["activated"] is False
    db.refresh(plan)
    assert plan.status == "delivered" and schedule == []
    assert activate_due_plans(db, today=clinic_today())["activated"] == []
    assert activate_due_plans(db, today=tomorrow)["activated"] == [plan.id]
    db.refresh(plan)
    assert plan.status == "active"
    assert len(_activations(db, plan.id)) == 1
    # Idempotent: an active plan is not found again.
    assert activate_due_plans(db, today=tomorrow + timedelta(days=1))["activated"] == []
    assert len(_activations(db, plan.id)) == 1


def test_only_a_date_the_patient_chose_and_an_acknowledged_plan_activate(db, schedule):
    from app.services.plan_activation import activate_due_plans

    today = clinic_today()
    # The approval pre-fills planned_start_date; that is not the patient's choice.
    _, prefilled = _delivered(db, user_id=601)
    prefilled.planned_start_date = _day(today)
    _, unread = _delivered(db, chosen=_day(today), acknowledged=False, user_id=602)
    _, chosen = _delivered(db, chosen=_day(today), user_id=603)
    db.commit()

    assert activate_due_plans(db, today=today)["activated"] == [chosen.id]
    db.refresh(prefilled)
    db.refresh(unread)
    assert prefilled.status == "delivered" and unread.status == "delivered"


def test_one_plan_that_cannot_activate_does_not_stop_the_others(db, schedule, monkeypatch):
    from app.services.plan_activation import activate_due_plans

    today = clinic_today()
    _, broken = _delivered(db, chosen=_day(today), user_id=611)
    _, healthy = _delivered(db, chosen=_day(today), user_id=612)
    original = RehabPlan.transition_to

    def transition_to(self, *args, **kwargs):
        if self.id == broken.id:
            raise RuntimeError("injected")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(RehabPlan, "transition_to", transition_to)

    summary = activate_due_plans(db, today=today)

    assert summary["activated"] == [healthy.id]
    assert summary["errors"] == [{"plan_id": broken.id, "error": "RuntimeError"}]
    db.refresh(broken)
    assert broken.status == "delivered" and _activations(db, broken.id) == []


def test_the_doctor_route_activates_without_a_readiness_review(db, schedule, monkeypatch):
    from app.api.endpoints import plan_approval

    monkeypatch.setattr(plan_approval, "verify_plan_access", lambda *args, **kwargs: None)
    _, plan = _delivered(db, chosen=_day(clinic_today()))

    out = plan_approval.activate_plan(
        plan_id=plan.id,
        db=db,
        current_user=SimpleNamespace(id=_DOCTOR, role="doctor"),
        clinic_id=_CLINIC,
    )

    assert out["success"] is True
    db.refresh(plan)
    assert plan.status == "active"
    [entry] = _activations(db, plan.id)
    assert entry.doctor_id == _DOCTOR
    assert ("generate", plan.id, False) in schedule


def test_the_scheduler_activates_due_plans_every_hour():
    from app.services import background_scheduler

    job = background_scheduler.plan_start_activation_job
    assert callable(job)
    source = inspect.getsource(background_scheduler.start_scheduler)
    assert 'id="plan_start_activation"' in source
    assert "plan_start_activation_job,\n        CronTrigger(minute=5)" in source
