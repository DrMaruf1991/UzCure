"""Plan-generation jobs must SURVIVE a process restart, not merely be tombstoned.

Reproduction suite for the restart-durability defect.

The queue is durable (a DB row) but the *execution* is not: liveness lives only in
`asyncio.create_task`, nothing resumes an interrupted job, and nothing on the row
lets anyone tell a live job from a dead one. A deploy mid-generation therefore
destroys 5-10 minutes of paid Opus work and requires a human to notice and retry.

Four distinct roots are asserted here, each independently:

  R1  No resumption. Startup recovery converts an interrupted job straight to
      terminal `failed`/PROCESS_RESTART. The work is not retried; the doctor must
      resubmit by hand.

  R2  The row cannot state its own condition. There is no owner and no heartbeat,
      so "orphaned" is *assumed* from single-instance timing rather than proven.
      Under App Service's overlapped recycle the new container's sweep runs while
      the old one is still generating, and it fails a job that is very much alive.

  R3  Shutdown abandons in-flight jobs. `_shutdown_sequence` closes WebSockets,
      stops the scheduler, closes Redis and disposes the DB engine (main.py:462)
      while a job task is still running — it never releases or drains the job.

  R4  Claiming a job is a silent no-op. `mark_running` filters on status=='queued'
      and returns None, so a worker that loses the claim race learns nothing and
      generates anyway — a second full Opus bill for one job.

Uses in-memory SQLite with the real model so it runs in CI on any database.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_event import PlanGenerationEvent
from tests.fixture_schema import create_tables

PRE_TERMINAL = ("queued", "running")


@pytest.fixture
def db():
    # StaticPool + check_same_thread=False: SqlJobRepo runs its writes through
    # db_in_thread(), so the session is legitimately touched from a worker thread.
    # A default in-memory SQLite engine would reject that — and would also hand
    # each connection its OWN empty database.
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    from app.models.plan_generation_call import PlanGenerationCall

    create_tables(
        engine,
        [PlanGenerationEvent.__table__, PlanGenerationJob.__table__, PlanGenerationCall.__table__],
    )
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _add(db, job_id: str, status: str, **kw) -> PlanGenerationJob:
    row = PlanGenerationJob(
        id=job_id,
        doctor_id=1,
        clinic_id=1,
        status=status,
        request_payload={"case_history_text": "x", "output_language": "en"},
        request_hash=f"h_{job_id}",
        created_at=datetime.now(timezone.utc),
        **kw,
    )
    db.add(row)
    db.commit()
    return row


# --------------------------------------------------------------------------
# R2 — the row must be able to state its own condition
# --------------------------------------------------------------------------


def test_row_carries_ownership_and_liveness_evidence():
    """Without an owner and a heartbeat, liveness is a guess, not a fact."""
    cols = PlanGenerationJob.__table__.columns.keys()
    for required in ("worker_id", "heartbeat_at", "attempt_count"):
        assert required in cols, (
            f"plan_generation_jobs has no {required!r}: a job cannot state whether "
            "it is alive, so recovery must ASSUME it is dead."
        )


def test_live_job_with_fresh_heartbeat_is_never_swept(db):
    """Overlapped recycle: the new container must not fail the old one's live job."""
    from app.features.plan_generation.jobs.recovery import recover_orphaned_jobs

    _add(
        db,
        "live",
        "running",
        worker_id="other-worker",
        heartbeat_at=datetime.now(timezone.utc),
        attempt_count=1,
    )
    recover_orphaned_jobs(db, worker_id="new-worker", schedule=lambda jid, p: None)

    row = db.query(PlanGenerationJob).filter_by(id="live").one()
    assert row.status == "running", (
        "a job heartbeating RIGHT NOW in another live process was swept — "
        "recovery is asserting on timing, not on evidence"
    )
    assert row.error_code != "PROCESS_RESTART"


def test_stale_heartbeat_is_treated_as_orphaned(db):
    """A heartbeat that stopped long ago is positive evidence the owner died."""
    from app.features.plan_generation.jobs.recovery import recover_orphaned_jobs

    _add(
        db,
        "dead",
        "running",
        worker_id="dead-worker",
        heartbeat_at=datetime.now(timezone.utc) - timedelta(hours=1),
        attempt_count=1,
    )
    recover_orphaned_jobs(db, worker_id="new-worker", schedule=lambda jid, p: None)

    row = db.query(PlanGenerationJob).filter_by(id="dead").one()
    assert row.status != "running", "a job whose owner stopped beating an hour ago was left running"


# --------------------------------------------------------------------------
# R1 — an interrupted job must be RESUMED, not tombstoned
# --------------------------------------------------------------------------


def test_interrupted_job_is_requeued_for_retry_not_failed(db):
    """The whole point: a deploy must not destroy a paid generation."""
    from app.features.plan_generation.jobs.recovery import recover_orphaned_jobs

    _add(db, "j1", "running", worker_id="old", heartbeat_at=None, attempt_count=1)
    result = recover_orphaned_jobs(db, worker_id="new-worker", schedule=lambda jid, p: None)

    row = db.query(PlanGenerationJob).filter_by(id="j1").one()
    assert row.status == "queued", (
        f"interrupted job went to {row.status!r} instead of being re-queued — "
        "the doctor's paid generation is destroyed by every deploy"
    )
    assert row.error_code != "PROCESS_RESTART"
    assert "j1" in result.resumed


def test_resumed_job_is_actually_handed_to_the_worker(db):
    """Re-queueing without scheduling recreates the stuck-queued trap this
    module's docstring warns about: never swept, yet returned by the
    Idempotency-Key lookup, permanently blocking regeneration."""
    from app.features.plan_generation.jobs import recovery

    _add(db, "j2", "queued", worker_id=None, heartbeat_at=None, attempt_count=0)

    scheduled: list[str] = []
    result = recovery.recover_orphaned_jobs(
        db, worker_id="new-worker", schedule=lambda jid, payload: scheduled.append(jid)
    )

    assert scheduled == ["j2"], (
        "recovery re-queued the job but never handed it to a worker — "
        f"it is stuck queued and unowned forever (scheduled={scheduled})"
    )
    assert result.resumed == ["j2"]


def test_attempts_are_bounded_so_a_poison_job_cannot_loop(db):
    """A job that kills the process must not resurrect itself at once. It is
    no longer failed (NEVER-FAIL-TRANSIENT c13): it waits for the AI service
    with a backoff (15 s doubling to 300 s), the dispatcher does not claim it
    before then, and the operator is alerted once the waits are sustained."""
    from app.features.plan_generation.jobs.ai_service_wait import WAIT_STEP, not_yet_due
    from app.features.plan_generation.jobs.recovery import MAX_ATTEMPTS, recover_orphaned_jobs

    _add(db, "poison", "running", worker_id="old", heartbeat_at=None, attempt_count=MAX_ATTEMPTS)
    scheduled: list[str] = []
    result = recover_orphaned_jobs(
        db, worker_id="new-worker", schedule=lambda jid, p: scheduled.append(jid)
    )

    row = db.query(PlanGenerationJob).filter_by(id="poison").one()
    assert row.status == "queued" and row.progress_step == WAIT_STEP
    assert result.waiting == ["poison"] and scheduled == [], "resumed at once"
    assert not_yet_due(db, ["poison"]) == {"poison"}, "claimable before its backoff"



def test_no_pre_terminal_row_is_left_unowned_after_recovery(db):
    """The safety invariant the original tombstone design bought with termination.

    After the sweep every pre-terminal row is either owned-and-scheduled by this
    process or terminal. Never queued-and-unowned.
    """
    from app.features.plan_generation.jobs import recovery

    _add(db, "a", "queued", attempt_count=0)
    _add(db, "b", "running", worker_id="old", attempt_count=1)
    _add(db, "c", "running", worker_id="old", attempt_count=recovery.MAX_ATTEMPTS)

    scheduled: list[str] = []
    recovery.recover_orphaned_jobs(
        db, worker_id="w", schedule=lambda jid, payload: scheduled.append(jid)
    )

    # Owned-and-scheduled, or waiting for the AI service with a backoff (the
    # dispatcher's poll claims it when due, NEVER-FAIL-TRANSIENT). Never failed.
    from app.features.plan_generation.jobs.ai_service_wait import WAIT_STEP

    for row in db.query(PlanGenerationJob).all():
        assert row.status != "failed", row.id
        if row.status in PRE_TERMINAL:
            assert row.id in scheduled or row.progress_step == WAIT_STEP, (
                f"job {row.id!r} left {row.status!r} but nothing is running it"
            )


# --------------------------------------------------------------------------
# R3 — shutdown must release in-flight jobs before the engine goes away
# --------------------------------------------------------------------------


def test_shutdown_releases_inflight_jobs_owned_by_this_worker(db):
    """Released rows are picked up by the next process instantly, with no
    heartbeat-timeout wait and no lost attempt."""
    from app.features.plan_generation.jobs.recovery import release_jobs_for_shutdown

    _add(
        db,
        "mine",
        "running",
        worker_id="me",
        heartbeat_at=datetime.now(timezone.utc),
        attempt_count=1,
    )
    _add(
        db,
        "theirs",
        "running",
        worker_id="someone-else",
        heartbeat_at=datetime.now(timezone.utc),
        attempt_count=1,
    )

    released = release_jobs_for_shutdown(db, worker_id="me")

    mine = db.query(PlanGenerationJob).filter_by(id="mine").one()
    theirs = db.query(PlanGenerationJob).filter_by(id="theirs").one()
    assert released == 1
    assert mine.status == "queued" and mine.worker_id is None, (
        "this worker's in-flight job was not released on shutdown — the next "
        "process must wait out the heartbeat timeout to reclaim it"
    )
    assert theirs.status == "running", "shutdown released a job belonging to another worker"


def test_shutdown_sequence_releases_jobs_before_disposing_the_engine():
    """Ordering matters: releasing needs a working DB connection."""
    import app.main as main_mod

    src = inspect.getsource(main_mod.lifespan)
    assert "release_jobs_for_shutdown(" in src, (
        "graceful shutdown never releases in-flight plan jobs — it disposes the "
        "DB engine out from under a running generation (main.py:462)"
    )
    # Compare the CALL SITES, not prose: a comment mentioning "dispose" must not
    # decide this assertion.
    release_at = src.index("release_jobs_for_shutdown(_rel_db")
    dispose_at = src.index("db_engine.dispose()")
    assert release_at < dispose_at, (
        "jobs are released after the DB engine is disposed, so the release cannot commit"
    )


# --------------------------------------------------------------------------
# R4 — claiming a job must be an assertion, not a silent no-op
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mark_running_reports_whether_the_claim_succeeded(db):
    """Two processes racing for one job: the loser must learn it lost."""
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    _add(db, "race", "queued", attempt_count=0)
    repo = SqlJobRepo(db)

    won = await repo.mark_running(job_id="race", step="s", worker_id="w1")
    lost = await repo.mark_running(job_id="race", step="s", worker_id="w2")

    assert won is True, "the winner was not told it acquired the job"
    assert lost is False, (
        "the LOSER of the claim race was told nothing and will generate anyway — "
        "one job, two full Opus bills"
    )


@pytest.mark.asyncio
async def test_claiming_stamps_owner_and_counts_the_attempt(db):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    _add(db, "claim", "queued", attempt_count=0)
    await SqlJobRepo(db).mark_running(job_id="claim", step="s", worker_id="w1")

    row = db.query(PlanGenerationJob).filter_by(id="claim").one()
    assert row.worker_id == "w1"
    assert row.attempt_count == 1, "the attempt was not counted, so the poison-pill bound is blind"
    assert row.heartbeat_at is not None, (
        "no initial heartbeat: the job looks stale the moment it starts"
    )
