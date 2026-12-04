"""The start date the patient chooses moves the task schedule (M1).

Choosing a start a week away used to leave the tasks generated for today in
place: the patient was shown work for days before the date they had picked.
The real set_start_date endpoint runs against a real session here.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_start_date_schedule.db")
os.environ.setdefault("ENVIRONMENT", "test")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import plans as plans_mod
from app.core.clinic_time import clinic_today
from app.models.ai_audit_log import AIAuditLog
from app.models.clinic import Clinic
from app.models.daily_task import DailyTask
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.plan_delivery_confirmation import PlanDeliveryConfirmation
from app.models.plan_exercise import PlanExercise
from app.models.plan_visibility import PlanVisibilityRule
from app.models.rehab_plan import RehabPlan
from app.models.sync_version import SyncVersion
from app.models.user import User
from app.services.plan_slicer import PlanSlicer
from app.services.task_scheduler import TaskSchedulerService
from tests.fixture_schema import create_tables, drop_tables

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)
TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    RehabPlan.__table__,
    PlanExercise.__table__,
    DailyTask.__table__,
    SyncVersion.__table__,
    PlanDeliveryConfirmation.__table__,
    AIAuditLog.__table__,
    PlanVisibilityRule.__table__,
]


def setup_function():
    drop_tables(engine, TABLES)
    create_tables(engine, TABLES)


def _delivered_plan_with_28_days():
    db = Session()
    clinic = Clinic(name="A", slug="a", address="x", is_active=True)
    db.add(clinic)
    db.flush()
    user = User(role="patient", is_active=True, phone="+998900000123", full_name="P")
    db.add(user)
    db.flush()
    patient = Patient(clinic_id=clinic.id, user_id=user.id, enrollment_status="active")
    db.add(patient)
    db.flush()
    plan = RehabPlan(
        clinic_id=clinic.id,
        patient_id=patient.id,
        status="delivered",
        is_approved=True,
        is_current_version=True,
        diagnosis="ischaemic stroke, right hemiparesis",
        duration_weeks=4,
        output_language="en",
        delivered_at=datetime.now(timezone.utc),
        earliest_start_days=0,
        latest_start_days=14,
    )
    db.add(plan)
    db.flush()
    db.add(PlanExercise(plan_id=plan.id, exercise_id="ex-1", exercise_name="Tekis yerda yurish"))
    db.add(
        PlanDeliveryConfirmation(
            plan_id=plan.id,
            patient_id=patient.id,
            clinic_id=clinic.id,
            acknowledged_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    sched = TaskSchedulerService(db)
    for d in range(28):
        sched._generate_for_plan(plan, clinic_today() + timedelta(days=d), commit=False)
    db.commit()
    return db, clinic, patient, plan, user


def _choose(db, user, clinic, plan, start):
    token = type("T", (), {"id": user.id, "role": "patient"})()
    req = plans_mod.SetStartDateRequest(start_date=datetime.combine(start, datetime.min.time()).isoformat())
    return plans_mod.set_start_date(plan.id, req, token_data=token, db=db, clinic_id=clinic.id)


def _pending_dates(db, plan):
    return sorted(
        r.scheduled_date
        for r in db.query(DailyTask).filter(DailyTask.plan_id == plan.id, DailyTask.status == "pending")
    )


def test_later_start_removes_tasks_before_it():
    db, clinic, patient, plan, user = _delivered_plan_with_28_days()
    today = clinic_today()
    assert today in _pending_dates(db, plan)
    out = _choose(db, user, clinic, plan, today + timedelta(days=7))
    pending = _pending_dates(db, plan)
    assert pending and pending[0] == today + timedelta(days=7)
    assert not [d for d in pending if d < today + timedelta(days=7)]
    assert out["schedule_shift_days"] == 0  # first choice: no previous date
    assert PlanSlicer(db).get_patient_today(patient.id)["progress"]["total"] == 0
    # a second choice reports the real signed shift, including backwards
    out = _choose(db, user, clinic, plan, today + timedelta(days=3))
    assert out["schedule_shift_days"] == -4
    assert _pending_dates(db, plan)[0] == today + timedelta(days=3)


def test_completed_tasks_are_kept():
    db, clinic, patient, plan, user = _delivered_plan_with_28_days()
    today = clinic_today()
    done = db.query(DailyTask).filter(DailyTask.plan_id == plan.id, DailyTask.scheduled_date == today).first()
    done.status = "completed"
    db.commit()
    _choose(db, user, clinic, plan, today + timedelta(days=7))
    kept = db.query(DailyTask).filter(DailyTask.id == done.id).first()
    assert kept is not None and kept.status == "completed"


def test_start_today_activates_and_keeps_today():
    db, clinic, patient, plan, user = _delivered_plan_with_28_days()
    today = clinic_today()
    out = _choose(db, user, clinic, plan, today)
    assert out["plan_status"] == "active"
    assert today in _pending_dates(db, plan)


def test_delay_moves_the_schedule_too():
    db, clinic, patient, plan, user = _delivered_plan_with_28_days()
    today = clinic_today()
    done = db.query(DailyTask).filter(DailyTask.plan_id == plan.id, DailyTask.scheduled_date == today).first()
    done.status = "completed"
    db.commit()
    token = type("T", (), {"id": user.id, "role": "patient"})()
    new = datetime.combine(today + timedelta(days=5), datetime.min.time())
    plans_mod.delay_plan_start(
        plan.id,
        plans_mod.DelayRequest(reason="work", new_start_date=new.isoformat()),
        token_data=token,
        db=db,
        clinic_id=clinic.id,
    )
    pending = _pending_dates(db, plan)
    assert pending[0] == today + timedelta(days=5)
    assert db.query(DailyTask).filter(DailyTask.id == done.id).first().status == "completed"


def _plan_with_a_naive_planned_start():
    # Postgres hands back planned_start_date timezone-aware while a patient's
    # "2026-10-26" parses naive: the shift subtraction raised TypeError, HTTP 500
    # (staging 2026-10-23, plan 9). SQLite hands it back naive, so an aware
    # chosen date reproduces the same mix here.
    db, clinic, patient, plan, user = _delivered_plan_with_28_days()
    plan.planned_start_date = datetime.combine(clinic_today(), datetime.min.time())
    db.commit()
    token = type("T", (), {"id": user.id, "role": "patient"})()
    aware = datetime.combine(clinic_today() + timedelta(days=3), datetime.min.time(), tzinfo=timezone.utc)
    return db, clinic, plan, token, aware


def test_set_start_date_shifts_across_timezone_forms():
    db, clinic, plan, token, aware = _plan_with_a_naive_planned_start()
    req = plans_mod.SetStartDateRequest(start_date=aware.isoformat())
    out = plans_mod.set_start_date(plan.id, req, token_data=token, db=db, clinic_id=clinic.id)
    assert out["schedule_shift_days"] == 3
    assert _pending_dates(db, plan)[0] == clinic_today() + timedelta(days=3)


def test_delay_shifts_across_timezone_forms():
    db, clinic, plan, token, aware = _plan_with_a_naive_planned_start()
    req = plans_mod.DelayRequest(reason="work", new_start_date=aware.isoformat())
    plans_mod.delay_plan_start(plan.id, req, token_data=token, db=db, clinic_id=clinic.id)
    assert plan.schedule_shift_days == 3
    assert _pending_dates(db, plan)[0] == clinic_today() + timedelta(days=3)


def _failing_reschedule(monkeypatch):
    real = TaskSchedulerService.reschedule_from_start

    def boom(self, plan_id):
        real(self, plan_id)
        raise RuntimeError("synthetic reschedule failure")

    monkeypatch.setattr(TaskSchedulerService, "reschedule_from_start", boom)


def test_a_failed_reschedule_keeps_the_old_date_and_tasks(monkeypatch):
    import pytest

    db, clinic, patient, plan, user = _delivered_plan_with_28_days()
    before = _pending_dates(db, plan)
    _failing_reschedule(monkeypatch)
    with pytest.raises(RuntimeError):
        _choose(db, user, clinic, plan, clinic_today() + timedelta(days=7))
    db.rollback()

    assert db.query(RehabPlan).filter(RehabPlan.id == plan.id).one().planned_start_date is None
    assert _pending_dates(db, plan) == before


def test_a_failed_delay_reschedule_keeps_the_old_date_and_tasks(monkeypatch):
    import pytest

    db, clinic, patient, plan, user = _delivered_plan_with_28_days()
    before = _pending_dates(db, plan)
    _failing_reschedule(monkeypatch)
    token = type("T", (), {"id": user.id, "role": "patient"})()
    new = datetime.combine(clinic_today() + timedelta(days=5), datetime.min.time())
    with pytest.raises(RuntimeError):
        plans_mod.delay_plan_start(
            plan.id,
            plans_mod.DelayRequest(reason="work", new_start_date=new.isoformat()),
            token_data=token,
            db=db,
            clinic_id=clinic.id,
        )
    db.rollback()

    stored = db.query(RehabPlan).filter(RehabPlan.id == plan.id).one()
    assert stored.planned_start_date is None and stored.delay_reason is None
    assert _pending_dates(db, plan) == before
