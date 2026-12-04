"""Activating a plan must retire its OWN superseded version, not every other plan.

`retire_superseded_pending_tasks` filtered on `plan_id != keep_plan_id` -- "any
other plan for this patient". The product explicitly supports two live plans per
patient (`MAX_PLANS_PER_PATIENT` defaults to 2), so that predicate deleted the
future prescription of a plan treating a completely different problem.

Proven against the real service before the fix: activating a knee plan removed
all future pending tasks of a concurrently ACTIVE cardiac-rehab plan. Recovery
is impossible -- `get_or_generate_today_tasks` only regenerates a day that has
ZERO tasks, and `generate_tasks_for_date` picks the patient's plan with
`.first()`. The cardiac prescription is gone, silently; the patient stops doing
it and nothing reports that.

These tests exercise the real query against real rows. The previous test for
this behaviour asserted on SOURCE TEXT (`"DailyTask.plan_id != keep_plan_id" in
body`) and therefore PINNED the defect: it would have failed on the fix and
passed on the bug.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.db.database import SessionLocal, engine
from app.models.daily_task import DailyTask
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.services.task_scheduler import TaskSchedulerService
from app.core.clinic_time import clinic_today
from tests.fixture_schema import create_tables

_PID = 90210
_CLINIC = 90211


@pytest.fixture
def db():
    from tests.support import ensure_patient_row

    create_tables(
        engine,
        [RehabPlan.__table__, DailyTask.__table__, PlanExercise.__table__],
    )
    s = SessionLocal()
    s.query(DailyTask).filter(DailyTask.patient_id == _PID).delete()
    s.query(RehabPlan).filter(RehabPlan.patient_id == _PID).delete()
    # `patients` must hold _PID before any plan can reference it. SQLite does
    # not enforce that and let this file run for months; Postgres, which is what
    # production runs, rejects every insert with rehab_plans_patient_id_fkey.
    ensure_patient_row(s, patient_id=_PID, clinic_id=_CLINIC)
    s.commit()
    try:
        yield s
    finally:
        s.query(DailyTask).filter(DailyTask.patient_id == _PID).delete()
        s.query(RehabPlan).filter(RehabPlan.patient_id == _PID).delete()
        s.commit()
        s.close()


def _plan(db, plan_id: int, *, parent: int | None = None,
          current: bool = True) -> RehabPlan:
    p = RehabPlan(
        id=plan_id,
        patient_id=_PID,
        parent_plan_id=parent,
        status="active",
        diagnosis="test",
        is_current_version=current,
    )
    db.add(p)
    db.commit()
    return p


def _task_extra(references: dict) -> dict:
    """Fill any other NOT NULL column the model declares, so the fixture is not
    coupled to the table's full shape.

    A NOT NULL column that is a FOREIGN KEY cannot take the placeholder 1.
    SQLite accepted that and Postgres does not, which is why this file could
    never run against the database production actually uses. Those columns come
    from `references`, holding ids this fixture really created.
    """
    extra = {}
    for col in DailyTask.__table__.columns:
        if col.name in {"id", "patient_id", "plan_id", "scheduled_date", "status"}:
            continue
        if col.nullable or col.default is not None or col.server_default is not None:
            continue
        if col.foreign_keys:
            assert col.name in references, (
                f"daily_tasks.{col.name} is a NOT NULL foreign key this fixture does not "
                "create; add it to `references` rather than letting it default to 1"
            )
            extra[col.name] = references[col.name]
            continue
        extra[col.name] = 1 if str(col.type).upper().startswith("INT") else "x"
    return extra


def _task(db, plan_id: int, *, days: int, status: str = "pending") -> DailyTask:
    from tests.support import ensure_plan_exercise

    references = {
        "plan_exercise_id": ensure_plan_exercise(db, plan_id=plan_id, clinic_id=_CLINIC),
        "clinic_id": _CLINIC,
    }
    t = DailyTask(
        patient_id=_PID,
        plan_id=plan_id,
        scheduled_date=clinic_today() + timedelta(days=days),
        status=status,
        **_task_extra(references),
    )
    db.add(t)
    db.commit()
    return t


def _remaining(db, plan_id: int) -> int:
    return db.query(DailyTask).filter(DailyTask.plan_id == plan_id).count()


def test_a_concurrently_active_unrelated_plan_is_untouched(db):
    """THE REGRESSION. A cardiac plan must survive activating a knee plan."""
    _plan(db, 1001)                      # cardiac rehab, unrelated lineage
    _plan(db, 2001)                      # knee, being activated
    for d in (1, 2, 3):
        _task(db, 1001, days=d)
    _task(db, 2001, days=1)

    TaskSchedulerService(db).retire_superseded_pending_tasks(patient_id=_PID, keep_plan_id=2001)

    assert _remaining(db, 1001) == 3, (
        "activating one plan deleted a different, concurrently active plan's "
        "future prescription; the patient silently stops doing it"
    )


def test_the_superseded_version_of_the_same_lineage_is_retired(db):
    """The behaviour the function exists for must still work."""
    _plan(db, 3001)                      # v1.0
    _plan(db, 3002, parent=3001)         # v1.1, being activated
    _task(db, 3001, days=1)
    _task(db, 3001, days=2)
    _task(db, 3002, days=1)

    removed = TaskSchedulerService(db).retire_superseded_pending_tasks(
        patient_id=_PID, keep_plan_id=3002
    )

    assert removed == 2
    assert _remaining(db, 3001) == 0
    assert _remaining(db, 3002) == 1, "the incoming version's own tasks must survive"


def test_a_grandparent_version_is_retired_too(db):
    """v1.0 -> v1.1 -> v1.2: activating v1.2 must clear both ancestors."""
    _plan(db, 4001)
    _plan(db, 4002, parent=4001)
    _plan(db, 4003, parent=4002)
    _task(db, 4001, days=1)
    _task(db, 4002, days=1)
    _task(db, 4003, days=1)

    TaskSchedulerService(db).retire_superseded_pending_tasks(patient_id=_PID, keep_plan_id=4003)

    assert _remaining(db, 4001) == 0
    assert _remaining(db, 4002) == 0
    assert _remaining(db, 4003) == 1


def test_completed_history_is_never_deleted(db):
    """A task the patient already did is adherence evidence."""
    _plan(db, 5001)
    _plan(db, 5002, parent=5001)
    _task(db, 5001, days=1, status="completed")
    _task(db, 5001, days=2, status="skipped")
    _task(db, 5001, days=3, status="pending")

    TaskSchedulerService(db).retire_superseded_pending_tasks(patient_id=_PID, keep_plan_id=5002)

    assert _remaining(db, 5001) == 2


def test_past_pending_tasks_are_left_alone(db):
    """Yesterday's missed session is a fact, not a future prescription."""
    _plan(db, 6001)
    _plan(db, 6002, parent=6001)
    _task(db, 6001, days=-2)
    _task(db, 6001, days=+2)

    TaskSchedulerService(db).retire_superseded_pending_tasks(patient_id=_PID, keep_plan_id=6002)

    assert _remaining(db, 6001) == 1


def test_a_cyclic_parent_link_cannot_hang_the_walk(db):
    """A corrupt lineage row must not spin the activation path forever."""
    # Built by UPDATE, not by INSERT. parent_plan_id is a real foreign key, so
    # neither row of a cycle can be inserted naming the other before it exists
    # -- which is also the only way this corruption can arise in production.
    _plan(db, 7001)
    _plan(db, 7002)
    db.query(RehabPlan).filter(RehabPlan.id == 7001).update({"parent_plan_id": 7002})
    db.query(RehabPlan).filter(RehabPlan.id == 7002).update({"parent_plan_id": 7001})
    db.commit()
    _task(db, 7001, days=1)

    TaskSchedulerService(db).retire_superseded_pending_tasks(patient_id=_PID, keep_plan_id=7002)


def test_a_superseded_plan_with_NO_lineage_link_is_still_retired(db):
    """THE REGRESSION IN THE FIX ITSELF.

    Scoping to the version lineage was right and was INERT: `plan_writer` never
    wrote `parent_plan_id`, so every v2 plan is lineage-orphaned,
    `_version_lineage_ids` collapsed to `[keep_plan_id]`, and the filter matched
    NOTHING -- silently restoring the union-of-two-versions defect it was
    written to fix. Probed: two NULL-parent plans, 3 future tasks on the
    superseded one, removed=0.

    Delivery now records the lineage at supersede time. This covers the plans
    delivered before that, which will never gain a parent link: a plan that is
    not the incoming one and is NOT current is a superseded predecessor,
    because only one plan can be current per patient and clinic.
    """
    _plan(db, 8001, current=False)          # superseded, no parent link
    _plan(db, 8002, current=True)           # the incoming version
    for d in (1, 2, 3):
        _task(db, 8001, days=d)

    removed = TaskSchedulerService(db).retire_superseded_pending_tasks(
        patient_id=_PID, keep_plan_id=8002
    )

    assert removed == 3, "a lineage-orphaned superseded plan kept its tasks"
    assert _remaining(db, 8001) == 0


def test_a_concurrently_CURRENT_plan_is_still_spared(db):
    """The fallback must not become the blunt 'any other plan' rule again."""
    _plan(db, 9001, current=True)           # unrelated, still current
    _plan(db, 9002, current=True)           # incoming
    for d in (1, 2, 3):
        _task(db, 9001, days=d)

    TaskSchedulerService(db).retire_superseded_pending_tasks(
        patient_id=_PID, keep_plan_id=9002
    )

    assert _remaining(db, 9001) == 3, (
        "a plan that is still current is not a superseded version"
    )
