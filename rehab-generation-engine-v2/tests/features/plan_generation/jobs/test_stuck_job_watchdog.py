"""Restart recovery needs a clock, not only a boot.

`recover_orphaned_jobs` had exactly one caller — app/main.py:350, inside the
startup lifespan. So it only ever ran when the PROCESS restarted. A job whose
worker died while the process lived on (an exception that escaped the dispatch
task, a task dropped on the floor, an owner that lost its claim and stopped)
keeps its `running` row, with nothing running it, until the next deploy.

`reap_if_stale` is not that clock: it is a read-path reaper, reachable only when
the OWNING doctor polls that one job (routes.py:800), scoped to their doctor_id
and clinic_id. A job nobody is watching is never reached at all.

The fix gives the EXISTING sweep a clock of its own: `_sweep_loop`, a task
started with the dispatcher, sweeping once a minute. It began as a tick inside
the dispatcher loop and moved out so a slow sweep cannot delay a claim. Running
the sweep in a live process forces one correction, which
the second test below pins: `recover_orphaned_jobs` only treated a heartbeat as
evidence of life when the owner was a DIFFERENT worker. At startup that is
unreachable (`get_worker_id` mints a fresh uuid4 per process, so no surviving row
can be owned by the booting worker), but in a live process every job that
process is generating right now is owned by `me` and beating — and would have
been re-queued and generated a second time by its own watchdog.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.jobs import worker as worker_module
from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS
from app.features.plan_generation.jobs.recovery import recover_orphaned_jobs
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_DID = 7391
_CID = 93


@pytest.fixture
def db():
    create_tables(
        engine,
        [PlanGenerationJob.__table__, PlanGenerationEvent.__table__],
    )
    session = SessionLocal()
    seed(session, clinics=[_CID], users=[_DID]); session.commit()
    _purge(session)
    try:
        yield session
    finally:
        _purge(session)
        session.close()


def _purge(session) -> None:
    session.query(PlanGenerationEvent).filter(
        PlanGenerationEvent.job_id.like("watchdog-%")
    ).delete(synchronize_session=False)
    session.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete(
        synchronize_session=False
    )
    session.commit()


class _FastWake(asyncio.Event):
    """The dispatcher's idle wait, compressed from 5s to 10ms.

    `_dispatcher_loop` idles on `wait_for(_DISPATCH_WAKE.wait(),
    timeout=_IDLE_POLL_SECONDS)`, so an idle loop turns once every five seconds.
    That is the dispatcher's cadence; the sweep runs on its own clock in
    `_sweep_loop`. Both are compressed here for the same reason.
    """

    async def wait(self) -> bool:
        await asyncio.sleep(0.01)
        return True


def _isolate_dispatcher(monkeypatch) -> None:
    """`_DISPATCH_WAKE` is a module-global `asyncio.Event` created at import.

    Production has one event loop for the life of the process; pytest gives each
    async test its own, and an Event that has already been awaited in another
    loop raises "bound to a different event loop". Hand each test a fresh one.
    """
    monkeypatch.setattr(worker_module, "_DISPATCH_WAKE", _FastWake())
    monkeypatch.setattr(worker_module, "_DISPATCHED_IDS", set())


def _seed(db, job_id: str, *, worker_id: str | None, heartbeat_age_s: float | None) -> None:
    now = datetime.now(timezone.utc)
    db.add(
        PlanGenerationJob(
            id=job_id,
            doctor_id=_DID,
            clinic_id=_CID,
            request_payload={"case_history_text": "x" * 40, "output_language": "en"},
            request_hash=f"h-{job_id}",
            status="running",
            progress_step="authoring",
            worker_id=worker_id,
            heartbeat_at=(
                None if heartbeat_age_s is None else now - timedelta(seconds=heartbeat_age_s)
            ),
            started_at=now - timedelta(seconds=205),
            attempt_count=1,
            created_at=now - timedelta(seconds=210),
        )
    )
    db.commit()


async def test_a_job_whose_worker_died_is_recovered_without_a_restart(db, monkeypatch):
    """No deploy, no doctor polling — the running process sweeps it itself."""
    _seed(
        db,
        "watchdog-dead",
        worker_id="host:999:deadbeef",
        heartbeat_age_s=HEARTBEAT_STALE_SECONDS + 5,
    )

    # Nothing may actually be dispatched: this test is about the sweep.
    _isolate_dispatcher(monkeypatch)
    monkeypatch.setattr(worker_module, "_STUCK_SWEEP_INTERVAL_SECONDS", 0.05, raising=False)

    # Wait for the real database sweep, not an assumed 500 ms execution time.
    # In the full PostgreSQL suite cancellation could interrupt its executor
    # before it committed, while the same test passed in isolation.
    swept = asyncio.Event()
    loop = asyncio.get_running_loop()
    sweep = worker_module._sweep_stuck_jobs

    def observed_sweep():
        result = sweep()
        loop.call_soon_threadsafe(swept.set)
        return result

    monkeypatch.setattr(worker_module, "_sweep_stuck_jobs", observed_sweep)

    task = asyncio.create_task(worker_module._sweep_loop())
    try:
        await asyncio.wait_for(swept.wait(), timeout=5)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    db.expire_all()
    row = db.get(PlanGenerationJob, "watchdog-dead")
    assert row.status == "queued", "a dead worker's job was never swept"
    assert row.worker_id is None
    assert row.progress_step == "resuming_after_restart"


def test_the_sweep_leaves_a_job_this_process_is_still_generating_alone(db):
    """The regression a periodic sweep would otherwise cause: self-cannibalism.

    A live process runs its own watchdog, so the rows it owns and is beating for
    are in every sweep's candidate set. Re-queueing one buys a second
    frontier-tier generation for a request already in flight.
    """
    from app.features.plan_generation.jobs.identity import get_worker_id

    me = get_worker_id()
    _seed(db, "watchdog-mine", worker_id=me, heartbeat_age_s=1)

    scheduled: list[str] = []
    result = recover_orphaned_jobs(
        db, worker_id=me, schedule=lambda job_id, _p: scheduled.append(job_id)
    )

    assert "watchdog-mine" in result.left_alive
    assert scheduled == []
    db.expire_all()
    row = db.get(PlanGenerationJob, "watchdog-mine")
    assert row.status == "running"
    assert row.worker_id == me
    assert row.attempt_count == 1


def test_a_silent_owner_is_still_swept_whoever_it_is(db):
    """Liveness is the heartbeat, not the name on the row."""
    from app.features.plan_generation.jobs.identity import get_worker_id

    me = get_worker_id()
    _seed(db, "watchdog-silent", worker_id=me, heartbeat_age_s=HEARTBEAT_STALE_SECONDS + 5)

    scheduled: list[str] = []
    recover_orphaned_jobs(
        db, worker_id=me, schedule=lambda job_id, _p: scheduled.append(job_id)
    )

    assert scheduled == ["watchdog-silent"]
    db.expire_all()
    assert db.get(PlanGenerationJob, "watchdog-silent").status == "queued"


@pytest.mark.parametrize(
    "step,attempts",
    [
        ("queued", 0),
        # The rows the deleted read-path reaper's test spared (P2-T8): a job
        # handed back after a restart, and a doctor's retry, each with its
        # claim budget spent.
        ("awaiting_restart", 3),
        ("resuming_after_restart", 3),
        ("queued", 3),
    ],
)
async def test_a_job_merely_waiting_for_capacity_is_not_called_a_restart(
    db, monkeypatch, step, attempts
):
    """Backpressure is not an interruption.

    `queued` + unowned is what the dispatcher polls for every second, so such a
    row is either about to be claimed or is deliberately waiting behind
    PLAN_GENERATION_MAX_INFLIGHT while other generations finish. Sweeping it
    would rewrite `progress_step` — the field the doctor's screen renders — to
    "resuming_after_restart" on a job that never restarted, once a minute, and
    append an `orphan_readopted` event each time.
    """
    now = datetime.now(timezone.utc)
    db.add(
        PlanGenerationJob(
            id="watchdog-waiting",
            doctor_id=_DID,
            clinic_id=_CID,
            request_payload={"case_history_text": "x" * 40, "output_language": "en"},
            request_hash="h-waiting",
            status="queued",
            progress_step=step,
            attempt_count=attempts,
            created_at=now - timedelta(seconds=30),
        )
    )
    db.commit()

    swept = worker_module._sweep_stuck_jobs()

    assert "watchdog-waiting" not in swept["resumed"]
    assert "watchdog-waiting" not in swept["failed"]
    db.expire_all()
    row = db.get(PlanGenerationJob, "watchdog-waiting")
    assert row.status == "queued"
    assert row.progress_step == step
    assert (
        db.query(PlanGenerationEvent)
        .filter(PlanGenerationEvent.job_id == "watchdog-waiting")
        .count()
        == 0
    )


async def test_the_sweep_runs_repeatedly_not_once(monkeypatch):
    """Periodicity is the whole point; one sweep is what startup already gave us."""
    ticks: list[int] = []

    def _counting_sweep():
        ticks.append(len(ticks))
        return {"resumed": [], "failed": [], "approvals_completed": [], "approvals_released": []}

    _isolate_dispatcher(monkeypatch)
    monkeypatch.setattr(worker_module, "_sweep_stuck_jobs", _counting_sweep, raising=False)
    monkeypatch.setattr(worker_module, "_STUCK_SWEEP_INTERVAL_SECONDS", 0.05, raising=False)

    task = asyncio.create_task(worker_module._sweep_loop())
    try:
        await asyncio.sleep(0.4)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert len(ticks) >= 3, f"sweep ran {len(ticks)} time(s); it must run on a clock"


async def test_a_failing_sweep_does_not_stop_the_dispatcher(monkeypatch):
    """Recovery is a watchdog, not a gate: a bad sweep must not stall dispatch."""
    polls: list[int] = []
    sweeps: list[int] = []

    def _exploding_sweep():
        sweeps.append(len(sweeps))
        raise RuntimeError("database is briefly unreachable")

    def _poll():
        polls.append(len(polls))
        return []

    _isolate_dispatcher(monkeypatch)
    monkeypatch.setattr(worker_module, "_queued_jobs", _poll)
    monkeypatch.setattr(worker_module, "_sweep_stuck_jobs", _exploding_sweep, raising=False)
    monkeypatch.setattr(worker_module, "_STUCK_SWEEP_INTERVAL_SECONDS", 0.05, raising=False)

    tasks = [
        asyncio.create_task(worker_module._dispatcher_loop()),
        asyncio.create_task(worker_module._sweep_loop()),
    ]
    try:
        await asyncio.sleep(0.3)
        assert not any(task.done() for task in tasks), "a failing sweep ended a loop"
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with pytest.raises(asyncio.CancelledError):
                await task

    assert len(polls) >= 2
    assert len(sweeps) >= 2
