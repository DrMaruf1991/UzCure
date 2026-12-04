"""Startup recovery of plan-generation jobs orphaned by a process crash/restart.

Guards the V10 durability fix: the in-process worker holds a job's liveness only in
memory, so a crash/restart abandons any job not yet terminal. recover_orphaned_jobs()
(called once at startup, before requests are accepted) must move BOTH pre-terminal
states — 'running' (mid-execution) and 'queued' (created but never started) — to
'failed'/PROCESS_RESTART, and leave every terminal/other state untouched. Recovering
the 'queued' state is the heart of the fix: a queued orphan is otherwise never swept
and the Idempotency-Key lookup keeps handing the doctor the dead job_id, permanently
blocking regeneration.

These tests deliberately call recover_orphaned_jobs WITHOUT a `schedule`, which pins
the fallback contract: with no worker to hand a job to, re-queueing it would leave it
queued-and-unowned — the exact stuck-job trap described above — so it must still be
tombstoned. The resume path (a scheduler IS supplied, the normal production case) is
covered by test_job_restart_durability.py.

Uses an in-memory SQLite DB with the real PlanGenerationJob model so it runs in CI
regardless of the configured database.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.database import Base
from app.features.plan_generation.jobs.recovery import recover_orphaned_jobs
from app.models.plan_generation_job import PlanGenerationJob


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    from app.models.plan_generation_event import PlanGenerationEvent

    Base.metadata.create_all(
        engine, tables=[PlanGenerationJob.__table__, PlanGenerationEvent.__table__]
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

    # Exactly the two queued + one running orphan.
    assert recovered.total == 3
    assert sorted(recovered.failed) == ["q1", "q2", "r1"]
    assert recovered.resumed == []


@pytest.mark.parametrize("job_id", ["q1", "q2", "r1"])
def test_orphans_become_failed_process_restart(db, job_id):
    # Seeded with a real stage so the assertion below proves it survives.
    _add(db, "q1", "queued", "pmid_verify")
    _add(db, "q2", "queued", "pmid_verify")
    _add(db, "r1", "running", "pmid_verify")
    db.commit()

    recover_orphaned_jobs(db)

    job = db.get(PlanGenerationJob, job_id)
    assert job.status == "failed"
    assert job.error_code == "PROCESS_RESTART"
    # The stage the job reached is the only record of WHERE it stopped, and it
    # is what the review screen names and what a resume re-enters at. "status"
    # already carries the failure, so the step is left alone.
    assert job.progress_step == "pmid_verify"
    assert job.completed_at is not None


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
    _add(db, "q1", "queued")  # an orphan must be present so the sweep runs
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

    assert first.total == 2
    # Nothing left pre-terminal after the first pass.
    assert second.total == 0


def test_recovery_message_is_not_hardcoded_uzbek(db):
    _add(db, "q1", "queued")
    db.commit()

    recover_orphaned_jobs(db)

    job = db.get(PlanGenerationJob, "q1")
    assert "Qayta urinib" not in (job.error_message or "")
    assert "restart" in job.error_message.lower()
