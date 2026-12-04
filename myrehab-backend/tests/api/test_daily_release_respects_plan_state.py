"""A paused or superseded plan must never release another day of tasks.

v7 section 24 lists this among the domain scenarios that must be verifiably
true:

    - paused/edited plan preventing stale next-day release;
    - completed historical days remaining immutable after future edits;

The execution layer is already covered — test_daily_task_strict_clinic_filter.py
proves a paused plan's task cannot be started or completed. But that is the
second line of defence. The first is that the task should never have been
materialised at all, and the GENERATION layer had no test: a search of tests/
finds `generate_tasks_for_date` only as a stub inside test_scheduler_authz.py,
never actually exercised.

The harm is concrete: a patient whose clinician paused their plan would keep
receiving exercises the clinician had stopped.

WHAT MUTATION TESTING SHOWED

The same predicate is enforced TWICE, and each copy is independently sufficient:

    task_scheduler.py:191-193   in the Patient/RehabPlan join
    task_scheduler.py:205-207   again when the plan is re-read per patient

        RehabPlan.is_approved == True,
        RehabPlan.is_current_version == True,
        RehabPlan.status.in_(["approved", "active"]),

Removing either copy alone changes nothing — these tests still passed, which is
worth knowing, because it means a reviewer deleting one "redundant" filter gets
no signal from the suite. Removing BOTH makes the three negative tests below
fail with their own messages. That is the sense in which they are real: they
assert the behaviour, and the behaviour currently has two independent guards.

These tests exercise the real TaskSchedulerService against a real session.
"""

from __future__ import annotations

import os
from datetime import timedelta
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_daily_release_plan_state.db")
os.environ.setdefault("ENVIRONMENT", "test")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


from app.core.clinic_time import clinic_today
from app.models.clinic import Clinic
from app.models.daily_task import DailyTask
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.models.sync_version import SyncVersion
from app.models.user import User
from app.services.task_scheduler import TaskSchedulerService

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    RehabPlan.__table__,
    PlanExercise.__table__,
    DailyTask.__table__,
    SyncVersion.__table__,
]


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


def _seed(*, status="active", is_approved=True, is_current_version=True):
    db = TestingSessionLocal()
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
        status=status,
        is_approved=is_approved,
        is_current_version=is_current_version,
        diagnosis="ischaemic stroke, right hemiparesis",
        duration_weeks=4,
        output_language="en",
    )
    db.add(plan)
    db.flush()
    plan_exercise = PlanExercise(
        plan_id=plan.id,
        exercise_id="ex-1",
        exercise_name="Tekis yerda yurish",
    )
    db.add(plan_exercise)
    db.commit()
    return db, clinic, patient, plan, plan_exercise


def _tasks_for(db, patient_id, target):
    return (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient_id, DailyTask.scheduled_date == target)
        .count()
    )


def test_active_plan_releases_tomorrow():
    """The control: without this passing, the tests below prove nothing."""
    db, _clinic, patient, _plan, _px = _seed(status="active")
    try:
        tomorrow = clinic_today() + timedelta(days=1)
        TaskSchedulerService(db).generate_tasks_for_date(tomorrow)
        assert _tasks_for(db, patient.id, tomorrow) > 0, (
            "an approved, current, active plan must materialise tomorrow's tasks — "
            "if it does not, the negative tests below are vacuous"
        )
    finally:
        db.close()


def test_paused_plan_does_not_release_tomorrow():
    db, _clinic, patient, _plan, _px = _seed(status="paused")
    try:
        tomorrow = clinic_today() + timedelta(days=1)
        TaskSchedulerService(db).generate_tasks_for_date(tomorrow)
        assert _tasks_for(db, patient.id, tomorrow) == 0, (
            "a paused plan released another day of exercises — the patient would "
            "keep receiving work their clinician stopped"
        )
    finally:
        db.close()


def test_superseded_version_does_not_release_tomorrow():
    """A clinician edit creates a new version; the old one must go quiet."""
    db, _clinic, patient, _plan, _px = _seed(is_current_version=False)
    try:
        tomorrow = clinic_today() + timedelta(days=1)
        TaskSchedulerService(db).generate_tasks_for_date(tomorrow)
        assert _tasks_for(db, patient.id, tomorrow) == 0, (
            "a superseded plan version released tasks — the patient would receive "
            "instructions from a plan the clinician has already replaced"
        )
    finally:
        db.close()


def test_unapproved_plan_does_not_release_tomorrow():
    """AI must never reach the patient without explicit clinician approval."""
    db, _clinic, patient, _plan, _px = _seed(is_approved=False, status="approved")
    try:
        tomorrow = clinic_today() + timedelta(days=1)
        TaskSchedulerService(db).generate_tasks_for_date(tomorrow)
        assert _tasks_for(db, patient.id, tomorrow) == 0, (
            "an unapproved plan released tasks to the patient"
        )
    finally:
        db.close()


def test_completed_history_survives_phase_regeneration():
    """v7 section 24: completed historical days remain immutable after edits."""
    db, clinic, patient, plan, plan_exercise = _seed(status="active")
    try:
        yesterday = clinic_today() - timedelta(days=1)
        done = DailyTask(
            patient_id=patient.id,
            plan_id=plan.id,
            plan_exercise_id=plan_exercise.id,
            clinic_id=clinic.id,
            scheduled_date=yesterday,
            status="completed",
            exercise_name="Tekis yerda yurish",
        )
        db.add(done)
        db.commit()
        done_id = done.id

        TaskSchedulerService(db).regenerate_after_phase_change(plan.id)
        db.commit()

        survivor = db.query(DailyTask).filter(DailyTask.id == done_id).first()
        assert survivor is not None, (
            "a completed historical day was deleted by a phase change — adherence "
            "history and audit would silently lose it"
        )
        assert survivor.status == "completed"
    finally:
        db.close()
