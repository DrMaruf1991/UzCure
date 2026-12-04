"""Recovery of plan-generation jobs orphaned by a process crash/restart.

Guards the V10 durability fix: the in-process worker holds a job's liveness only
in memory, so a crash/restart abandons any job not yet terminal.

NOTHING IS FAILED (owner decision NEVER-FAIL-TRANSIENT, 2026-10-04). These tests
used to pin a no-scheduler sweep that tombstoned every orphan as
failed/PROCESS_RESTART, because a queued-and-unowned row was then never claimed.
The dispatcher's queue poll (worker._queued_jobs) claims such a row now, so a
sweep with no scheduler re-queues a dead `running` claim, leaves an unowned
`queued` row where it is, and fails nothing. Terminal rows stay untouched.

Uses an in-memory SQLite DB with the real PlanGenerationJob model so it runs in CI
regardless of the configured database.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.jobs.recovery import recover_orphaned_jobs
from app.models.plan_generation_job import PlanGenerationJob
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    from app.models.plan_generation_event import PlanGenerationEvent

    create_tables(
        engine, [PlanGenerationJob.__table__, PlanGenerationEvent.__table__]
    )
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _add(db, job_id: str, status: str, progress_step: str | None = None) -> None:
    db.add(
        PlanGenerationJob(
            id=job_id,
            doctor_id=1,
            clinic_id=1,
            status=status,
            progress_step=progress_step,
            request_payload={},
            request_hash=f"h_{job_id}",
            created_at=datetime.now(timezone.utc),
        )
    )


def test_empty_db_recovers_nothing(db):
    assert recover_orphaned_jobs(db).total == 0


def test_recovers_queued_and_running_only(db):
    for jid, status in [
        ("q1", "queued"),
        ("q2", "queued"),
        ("r1", "running"),
        ("s1", "succeeded"),
        ("f1", "failed"),
        ("c1", "cancelled"),
        ("a1", "approving"),
        ("ap1", "approved"),
    ]:
        _add(db, jid, status)
    db.commit()

    recovered = recover_orphaned_jobs(db)

    # The dead running claim is re-queued; the unowned queued rows already wait
    # for the dispatcher; nothing is failed.
    assert recovered.resumed == ["r1"]
    assert recovered.failed == [] and recovered.waiting == []
    assert sorted(recovered.left_alive) == ["q1", "q2"]


@pytest.mark.parametrize("job_id", ["q1", "q2", "r1"])
def test_orphans_are_never_failed(db, job_id):
    _add(db, "q1", "queued", "pmid_verify")
    _add(db, "q2", "queued", "pmid_verify")
    _add(db, "r1", "running", "pmid_verify")
    db.commit()

    recover_orphaned_jobs(db)

    job = db.get(PlanGenerationJob, job_id)
    assert job.status == "queued"
    assert job.error_code is None
    assert job.completed_at is None
    # A queued row keeps its step; a dead claim says it is resuming.
    assert job.progress_step == ("resuming_after_restart" if job_id == "r1" else "pmid_verify")


@pytest.mark.parametrize(
    "job_id,status",
    [
        ("s1", "succeeded"),
        ("f1", "failed"),
        ("c1", "cancelled"),
        ("a1", "approving"),
        ("ap1", "approved"),
    ],
)
def test_terminal_states_left_untouched(db, job_id, status):
    _add(db, "r1", "running")  # an orphan must be present so the sweep runs
    _add(db, job_id, status)
    db.commit()

    recover_orphaned_jobs(db)

    job = db.get(PlanGenerationJob, job_id)
    assert job.status == status
    if status != "failed":
        assert job.error_code != "PROCESS_RESTART"


def test_recovery_is_idempotent(db):
    _add(db, "q1", "queued")
    _add(db, "r1", "running")
    db.commit()

    first = recover_orphaned_jobs(db)
    second = recover_orphaned_jobs(db)

    assert first.resumed == ["r1"]
    # Nothing left for a second pass to repair.
    assert second.resumed == [] and second.failed == [] and second.waiting == []


def test_recovery_writes_no_failure_message(db):
    _add(db, "r1", "running")
    db.commit()

    recover_orphaned_jobs(db)

    job = db.get(PlanGenerationJob, "r1")
    assert job.error_message is None
