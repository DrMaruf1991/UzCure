"""Tasks for phase N are built from phase N's exercises only.

The approval writer stores ``sort_order = phase_number * 100 + i``, but
``_get_phase_exercises`` selected ``[(N-1)*100, N*100+99]`` -- so a patient on
phase 2 got phase 1's exercises scheduled too (duplicate tasks).
"""

import pytest

from app.core.clinic_time import clinic_today
from app.db.database import Base, engine, SessionLocal
from app.models.daily_task import DailyTask
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.services.task_scheduler import TaskSchedulerService
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from tests.support import ensure_referenced_rows

# plan_exercises has no SQLite variant (see test_plan_slicer_window.py).
pytestmark = pytest.mark.integration


@pytest.fixture()
def db():
    create_all_sqlite_safe(engine, Base)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def _plan(db, sort_orders, current_phase):
    ensure_referenced_rows(db, clinic_id=1, user_id=9002)
    pat = Patient(user_id=9002, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.flush()
    plan = RehabPlan(
        patient_id=pat.id, clinic_id=1, status="active", diagnosis="Test diagnosis",
        total_phases=3, current_phase_number=current_phase,
    )
    db.add(plan)
    db.flush()
    for so in sort_orders:
        db.add(PlanExercise(
            plan_id=plan.id, clinic_id=1, exercise_name=f"ex{so}", sort_order=so,
            exercise_id="neuro_brain_ul_reach_sit_001", days_per_week=7,
        ))
    db.flush()
    return plan


def _names(db, plan):
    return [e.exercise_name for e in TaskSchedulerService(db)._get_phase_exercises(plan, clinic_today())]


def test_phase_two_tasks_exclude_phase_one(db):
    plan = _plan(db, [100, 101, 102, 103, 200, 201, 202], current_phase=2)
    assert _names(db, plan) == ["ex200", "ex201", "ex202"]


def test_phase_one_tasks_are_phase_one(db):
    plan = _plan(db, [100, 101, 102, 103, 200, 201, 202], current_phase=1)
    assert _names(db, plan) == ["ex100", "ex101", "ex102", "ex103"]


def test_regenerate_after_advance_schedules_no_previous_phase_rows(db):
    plan = _plan(db, [100, 101, 102, 103, 200, 201, 202], current_phase=2)
    TaskSchedulerService(db).regenerate_after_phase_change(plan.id)
    phase2 = {e.id for e in db.query(PlanExercise).filter(
        PlanExercise.plan_id == plan.id, PlanExercise.sort_order >= 200)}
    tasks = db.query(DailyTask).filter(
        DailyTask.plan_id == plan.id, DailyTask.status == "pending",
        DailyTask.scheduled_date > clinic_today()).all()
    assert tasks and all(t.plan_exercise_id in phase2 for t in tasks)
    keys = [(t.scheduled_date, t.plan_exercise_id) for t in tasks]
    assert len(keys) == len(set(keys))


def test_legacy_sort_orders_still_get_tasks(db):
    plan = _plan(db, [0, 1, 2, 3], current_phase=1)
    created, _ = TaskSchedulerService(db)._generate_for_plan(plan, clinic_today(), commit=False)
    assert created == 4
