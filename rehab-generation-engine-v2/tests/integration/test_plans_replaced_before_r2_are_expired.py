"""v1187: rows a delivery left before the R2 fix are brought to the state delivery now leaves.

Before R2, a delivered revision cleared only the replaced plan's `is_current_version`; the replaced
plan kept 'active', and the open tasks task generation re-created for it afterwards stayed in place.
The R2 code refuses to execute them, but every reader that lists tasks by date alone
(GET /api/sessions/today, caregiver scope, exercise reminders) still showed them. v1187 expires those
plans and removes their open future tasks with delivery's own rule, reversibly.

PostgreSQL, migrated schema (the database is at head, so v1187 has run on it once, on no rows): the
test writes rows shaped as staging held them before the fix, runs v1187's upgrade, its downgrade and
its upgrade again on them, exactly as alembic loads the file (DD-9: it imports no live app code).
Runs in the tree host-integration/assemble.sh builds (the host endpoints are part of the proof).
"""
from __future__ import annotations

import importlib.util
import os
from datetime import timedelta
from pathlib import Path

import pytest

pytest.importorskip("app.api.endpoints.sessions", reason="host services absent: run in the assembled tree")

from sqlalchemy import text  # noqa: E402

from app.models.daily_task import DailyTask  # noqa: E402
from app.models.plan_exercise import PlanExercise  # noqa: E402
from tests.integration.test_a_superseded_plan_is_not_executable import (  # noqa: E402,F401
    _CID,
    _PID,
    _plan,
    db,
    patient_client,
)

pytestmark = pytest.mark.skipif(
    "postgresql" not in (os.environ.get("DATABASE_URL") or ""), reason="v1187 is a PostgreSQL migration"
)

NAME = "v1187_replaced_plans_are_expired"
VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"


def _migration():
    spec = importlib.util.spec_from_file_location(NAME, VERSIONS / f"{NAME}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(db, step: str) -> None:
    """Run v1187's upgrade or downgrade through alembic's Operations on its own connection."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    db.commit()
    with db.get_bind().connect() as connection:
        with connection.begin():
            with Operations.context(MigrationContext.configure(connection)):
                getattr(_migration(), step)()
    db.expire_all()


def _task(db, plan, day, status="pending") -> int:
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
    return task.id


def _snapshot(db) -> dict:
    """Every column of the patient's plans and tasks, as PostgreSQL renders them."""
    plans = db.execute(
        text("SELECT id, to_jsonb(p)::text FROM rehab_plans p WHERE patient_id = :p ORDER BY id"), {"p": _PID}
    ).fetchall()
    tasks = db.execute(
        text("SELECT id, to_jsonb(t)::text FROM daily_tasks t WHERE patient_id = :p ORDER BY id"), {"p": _PID}
    ).fetchall()
    return {"plans": [tuple(r) for r in plans], "tasks": [tuple(r) for r in tasks]}


def _status(db, plan_id: int) -> str:
    return db.execute(text("SELECT status FROM rehab_plans WHERE id = :i"), {"i": plan_id}).scalar_one()


def _ids(db, plan_id: int) -> set[int]:
    return set(db.execute(text("SELECT id FROM daily_tasks WHERE plan_id = :i"), {"i": plan_id}).scalars())


def _pre_fix_rows(db, day):
    """Staging before R2: the replaced plan still 'active' with open tasks re-created after delivery.

    `day` is the `clinic_day` fixture: the clinic day when the test runs (never the import-time day).
    """
    old = _plan(db, "old-squat", status="active", current=False, version=1.0)
    new = _plan(db, "new-bridge", status="delivered", current=True, version=1.1)
    candidate = _plan(db, "next-candidate", status="approved", current=False, version=1.2)
    rows = {
        "old_today": _task(db, old, day),
        "old_tomorrow": _task(db, old, day + timedelta(days=1)),
        "old_started_tomorrow": _task(db, old, day + timedelta(days=1), "started"),
        "old_done_today": _task(db, old, day, "completed"),
        "old_yesterday": _task(db, old, day - timedelta(days=2)),
        "new_today": _task(db, new, day),
    }
    return old, new, candidate, rows


def _assert_state_delivery_now_leaves(db, client, old, new, candidate, rows) -> None:
    assert _status(db, old.id) == "expired", "the replaced plan is still in force"
    assert _status(db, new.id) == "delivered" and _status(db, candidate.id) == "approved"
    gone = {rows["old_today"], rows["old_tomorrow"], rows["old_started_tomorrow"]}
    assert not gone & _ids(db, old.id), "the replaced plan's open future tasks are still listed"
    assert {rows["old_done_today"], rows["old_yesterday"]} <= _ids(db, old.id), "history was removed"
    listed = client.get("/api/sessions/today")
    assert listed.status_code == 200, listed.text
    # Open work listed today is the revision's; the replaced plan's completed task stays as history.
    assert {t["id"] for t in listed.json()["tasks"] if not t["is_completed"]} == {rows["new_today"]}
    assert {t["id"] for t in listed.json()["tasks"]} == {rows["new_today"], rows["old_done_today"]}
    today = client.get("/api/tasks/today")
    assert today.status_code == 200, today.text
    assert {db.get(DailyTask, t["id"]).plan_id for t in today.json()["tasks"]} == {new.id}


def test_the_pre_fix_rows_are_what_date_only_readers_listed(db, patient_client, clinic_day):
    """The reproduction: without v1187, GET /api/sessions/today lists the replaced plan's task."""
    old, new, candidate, rows = _pre_fix_rows(db, clinic_day)
    listed = {t["id"] for t in patient_client.get("/api/sessions/today").json()["tasks"]}
    assert rows["old_today"] in listed
    with pytest.raises(AssertionError):
        _assert_state_delivery_now_leaves(db, patient_client, old, new, candidate, rows)


def test_v1187_expires_the_replaced_plan_and_removes_its_open_future_tasks(db, patient_client, clinic_day):
    old, new, candidate, rows = _pre_fix_rows(db, clinic_day)
    _run(db, "upgrade")
    _assert_state_delivery_now_leaves(db, patient_client, old, new, candidate, rows)


def test_v1187_downgrade_restores_every_row_exactly_and_upgrade_is_idempotent(db, patient_client, clinic_day):
    old, new, candidate, rows = _pre_fix_rows(db, clinic_day)
    before = _snapshot(db)
    _run(db, "upgrade")
    after_first = _snapshot(db)
    assert after_first != before
    _run(db, "upgrade")
    assert _snapshot(db) == after_first, "a second upgrade changed rows"
    _run(db, "downgrade")
    assert _snapshot(db) == before, "the downgrade did not restore the rows exactly"
    _run(db, "upgrade")  # leave the database at head, with its archive tables
    _assert_state_delivery_now_leaves(db, patient_client, old, new, candidate, rows)
    # The archives are the migration role's alone: no other role holds a grant.
    grants = db.execute(
        text(
            """
            SELECT count(*) FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a
             WHERE c.relname IN ('superseded_plan_backfill_archive', 'superseded_task_backfill_archive')
               AND a.grantee <> c.relowner
            """
        )
    ).scalar_one()
    assert grants == 0


def test_the_archive_never_outlives_the_plan_it_copies(db, patient_client, clinic_day):
    """Erasing a plan (and so its patient) erases what v1187 archived for it."""
    old, _new, _candidate, _rows = _pre_fix_rows(db, clinic_day)
    _run(db, "upgrade")

    def archived() -> tuple[int, int]:
        return (
            db.execute(text("SELECT count(*) FROM superseded_plan_backfill_archive WHERE plan_id = :i"), {"i": old.id}).scalar_one(),
            db.execute(text("SELECT count(*) FROM superseded_task_backfill_archive WHERE plan_id = :i"), {"i": old.id}).scalar_one(),
        )

    assert archived() == (1, 3)
    for table in ("daily_tasks", "plan_exercises", "rehab_phases"):
        db.execute(text(f"DELETE FROM {table} WHERE plan_id = :i"), {"i": old.id})
    db.execute(text("DELETE FROM rehab_plans WHERE id = :i"), {"i": old.id})
    db.commit()
    assert archived() == (0, 0)
