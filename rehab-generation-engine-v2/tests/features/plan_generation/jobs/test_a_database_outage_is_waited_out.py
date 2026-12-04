"""A short database outage is waited out, a long one never duplicates a live
job, and a failed boot recovery still leaves the process a dispatcher
(durability review F6/F8, A-DUR-9)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import exc as sa_exc
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

from app.core import db_retry
from app.features.plan_generation.jobs import worker
from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.jobs.test_stuck_job_watchdog import _seed, db  # noqa: F401
from tests.unit.test_candidate_durable_recovery import no_sleep, request
from tests.fixture_schema import create_tables


def _unreachable() -> OperationalError:
    return OperationalError("SELECT 1", {}, Exception("server closed the connection unexpectedly"))


def test_an_unreachable_database_is_an_outage_and_a_refused_statement_is_not():
    assert db_retry.is_db_outage(_unreachable())
    assert db_retry.is_db_outage(OperationalError("SELECT 1", {}, SimpleNamespace(pgcode="53300")))
    assert not db_retry.is_db_outage(
        OperationalError("SELECT 1", {}, SimpleNamespace(pgcode="57014"))
    )
    assert not db_retry.is_db_outage(IntegrityError("INSERT", {}, SimpleNamespace(pgcode="23505")))


async def test_an_outage_is_retried_until_the_database_answers(monkeypatch):
    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0, 0, 0))
    attempts: list[int] = []

    async def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise _unreachable()
        return "answered"

    assert await db_retry.retry_db_outage(flaky, label="test") == "answered"
    assert len(attempts) == 3


async def test_an_outage_longer_than_the_budget_is_raised(monkeypatch):
    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0, 0))

    async def down():
        raise _unreachable()

    with pytest.raises(OperationalError):
        await db_retry.retry_db_outage(down, label="test")


async def test_a_refused_statement_is_not_retried():
    attempts: list[int] = []

    async def conflict():
        attempts.append(1)
        raise IntegrityError("INSERT", {}, SimpleNamespace(pgcode="23505"))

    with pytest.raises(IntegrityError):
        await db_retry.retry_db_outage(conflict, label="test")
    assert attempts == [1]


async def test_a_database_pause_mid_run_completes_the_generation_once(monkeypatch, tmp_path):
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from app.db import database
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_recovery import (
        CandidateRecoveryProvider,
    )
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        CheckpointEvidenceRetriever,
        CheckpointExerciseRepo,
        SqlCandidateCheckpoint,
    )
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0, 0, 0, 0, 0))
    # A file, not one shared in-memory connection: the checkpoint writes from
    # the pipeline's threads, and sqlite3 can crash the process when two
    # threads use one connection at once.
    engine = create_engine(
        f"sqlite:///{tmp_path / 'paused.db'}", connect_args={"check_same_thread": False}
    )
    # Events too: a pending checkpoint record reads the job's episode floor.
    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            PlanGenerationCall.__table__,
            PlanGenerationEvent.__table__,
        ],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    with factory() as session:
        session.add(
            PlanGenerationJob(
                id="paused-job",
                patient_id=1,
                clinic_id=2,
                doctor_id=3,
                request_payload={"case": "private clinical text"},
                request_hash="request",
                status="running",
                worker_id="worker",
            )
        )
        session.commit()

    pause = {"statements": 0}

    def unreachable(conn, cursor, statement, parameters, context, executemany):
        if pause["statements"] > 0:
            pause["statements"] -= 1
            raise OperationalError(
                statement, parameters, Exception("server closed the connection unexpectedly")
            )

    event.listen(engine, "before_cursor_execute", unreachable)
    provider = SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS))

    class PausesTheDatabaseDuringAuthoring:
        async def call_with_tool(self, req):
            answer = await provider.call_with_tool(req)
            if req.generation_stage == "author_grounded_rehabilitation_plan":
                pause["statements"] = 3  # the next three statements find no database
            return answer

    checkpoint = SqlCandidateCheckpoint(
        subject={"job_id": "paused-job", "patient_id": 1, "clinic_id": 2, "doctor_id": 3},
        policy_hash="policy",
        worker_id="worker",
    )
    try:
        outcome = await CandidatePipeline(
            llm=CandidateRecoveryProvider(
                PausesTheDatabaseDuringAuthoring(), checkpoint, sleep=no_sleep
            ),
            evidence_retriever=CheckpointEvidenceRetriever(BenchEvidence(), checkpoint),
            exercise_repo=CheckpointExerciseRepo(
                BenchExerciseRepo(pool=bench_pool(24)), checkpoint
            ),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
            provider_name="bench",
        ).run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    finally:
        event.remove(engine, "before_cursor_execute", unreachable)
        engine.dispose()

    assert pause["statements"] == 0, "the pause was never reached; the test proves nothing"
    assert outcome.disposition == "PROCEED"
    assert len(provider.calls) == 3, "a database pause must not buy any layer twice"


def test_a_database_error_is_classified_as_retryable_database_unavailability():
    from app.features.plan_generation.application.technical_failure import (
        technical_failure_summary,
    )
    from app.services.generation_episode import class_for_code

    assert technical_failure_summary(_unreachable())["code"] == "DATABASE_UNAVAILABLE"
    assert class_for_code("DATABASE_UNAVAILABLE") == "transient"


async def test_a_checkpoint_outage_is_not_reported_as_invalid_json():
    from app.features.plan_generation.application.candidate_pipeline import (
        CandidatePipeline,
        LayerCallFailed,
    )
    from app.features.plan_generation.policy import failure_policy as fp
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool

    class Unreachable:
        async def call_with_tool(self, req):
            raise _unreachable()

    pipeline = CandidatePipeline(
        llm=Unreachable(),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(4)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    with pytest.raises(LayerCallFailed) as failed:
        await pipeline._call(request())
    assert failed.value.decision.kind is not fp.FailureKind.INVALID_JSON


def test_a_retry_after_a_database_outage_rebuys_nothing_that_finished():
    """The outage judged no content, so the doctor's retry resumes; it must
    not re-author a plan that was complete when the database went away."""
    from app.features.plan_generation.infrastructure.candidate_checkpoint import reset_for_retry

    entries = {
        "llm:assess_patient_context:a": {"state": "complete", "attempts": 1},
        "llm:author_grounded_rehabilitation_plan:b": {"state": "complete", "attempts": 1},
    }
    kept, resets, start = reset_for_retry(
        {"entries": dict(entries)},
        error_code="DATABASE_UNAVAILABLE",
        progress_step="verify_complete_artifact",
    )
    assert (resets, start) == ([], None)
    assert kept["entries"] == entries


def test_the_sweep_does_not_readopt_a_silent_job_right_after_a_database_outage(
    db,  # noqa: F811
    monkeypatch,
    caplog,
):
    _seed(
        db, "watchdog-outage", worker_id="host:1:beef", heartbeat_age_s=HEARTBEAT_STALE_SECONDS * 2
    )
    monkeypatch.setattr(worker, "_LAST_DB_FAILURE_AT", time.monotonic())
    assert worker._sweep_stuck_jobs()["resumed"] == []
    db.expire_all()
    assert db.get(PlanGenerationJob, "watchdog-outage").status == "running"
    # What is known, not a claim: every fresh process defers too, database fine.
    assert "reason=database_not_seen_reachable_for_staleness_window" in caplog.text

    monkeypatch.setattr(
        worker, "_LAST_DB_FAILURE_AT", time.monotonic() - HEARTBEAT_STALE_SECONDS - 1
    )
    # Membership, not equality: the shared SQLite file can hold other tests' rows.
    assert "watchdog-outage" in worker._sweep_stuck_jobs()["resumed"]


async def test_a_failed_queue_poll_is_remembered_as_a_database_failure(monkeypatch):
    async def unreachable(fn):
        raise _unreachable()

    monkeypatch.setattr(worker, "db_in_thread", unreachable)
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    monkeypatch.setattr(worker, "_LAST_DB_FAILURE_AT", None)
    task = asyncio.create_task(worker._dispatcher_loop())
    try:
        await asyncio.sleep(0.1)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert worker._LAST_DB_FAILURE_AT is not None


def test_boot_starts_the_dispatcher_and_recovers_nothing_itself():
    """The sweep is the only recovery (review M8); a boot recovery that raised
    once skipped the dispatcher start and left the process without a watchdog
    (F8)."""
    import app.main as main

    lifespan = inspect.getsource(main.lifespan)
    assert "start_job_dispatcher()" in lifespan
    assert "recover_orphaned_jobs(" not in lifespan


# ── The dispatcher, when a row crashes before its claim ─────────────────────


async def _run_dispatcher(monkeypatch, poll, run_job, *, seconds: float = 0.3) -> None:
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    monkeypatch.setattr(worker, "_DISPATCHED_IDS", set())
    monkeypatch.setattr(worker, "_INFLIGHT_BY_CLINIC", {})
    monkeypatch.setattr(worker, "_TASK_BY_JOB", {})
    monkeypatch.setattr(worker, "_INFLIGHT_TASKS", set())
    monkeypatch.setattr(worker, "db_in_thread", poll)
    monkeypatch.setattr(worker, "_run_job", run_job)
    task = asyncio.create_task(worker._dispatcher_loop())
    try:
        await asyncio.sleep(seconds)
    finally:
        task.cancel()
        for job in list(worker._INFLIGHT_TASKS):
            job.cancel()
        await asyncio.gather(task, *list(worker._INFLIGHT_TASKS), return_exceptions=True)


_REAL_SLEEP = asyncio.sleep


class _VirtualTime:
    """The dispatcher's clock, back-off pause and idle wait on a virtual clock. Real 10 ms back-offs measured
    through the host's scheduler (15.6 ms timer granularity on Windows, more under load) produced gaps such as
    [0.047, 0.047, 0.141] and failed the policy assertions without any policy change."""

    def __init__(self) -> None:
        self.now = 1_000.0
        self.pauses: list[float] = []

    def clock(self) -> float:
        return self.now

    async def pause(self, seconds: float) -> None:
        self.pauses.append(seconds)
        self.now += seconds
        await _REAL_SLEEP(0)

    async def idle(self) -> None:
        self.now += worker._IDLE_POLL_SECONDS
        await _REAL_SLEEP(0)


async def _run_dispatcher_virtually(monkeypatch, poll, run_job, *, until) -> _VirtualTime:
    virtual = _VirtualTime()
    monkeypatch.setattr(worker, "_clock", virtual.clock)
    monkeypatch.setattr(worker, "_pause", virtual.pause)
    monkeypatch.setattr(worker, "_idle_wait", virtual.idle)
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    monkeypatch.setattr(worker, "_DISPATCHED_IDS", set())
    monkeypatch.setattr(worker, "_INFLIGHT_BY_CLINIC", {})
    monkeypatch.setattr(worker, "_TASK_BY_JOB", {})
    monkeypatch.setattr(worker, "_INFLIGHT_TASKS", set())
    monkeypatch.setattr(worker, "db_in_thread", poll)
    monkeypatch.setattr(worker, "_run_job", run_job)
    task = asyncio.create_task(worker._dispatcher_loop())
    try:
        for _ in range(100_000):
            if until(virtual):
                break
            await _REAL_SLEEP(0)
        else:
            raise AssertionError("the dispatcher never reached the test's condition")
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    return virtual


async def test_a_row_that_crashes_before_its_claim_does_not_starve_the_rows_behind_it(
    monkeypatch,
):
    """At the in-flight ceiling, a row that crashed was re-dispatched first at
    every poll and took the last slot, so the row behind it never ran. It is
    skipped for one idle interval, and the freed slot is refilled at once."""
    started: list[str] = []

    async def poll(fn):
        return [("crashes-first", 1), ("waits-behind", 2)]

    async def run_job(*, job_id, payload=None):
        started.append(job_id)
        if job_id == "crashes-first":
            raise RuntimeError("crashed before its claim")
        await asyncio.Event().wait()

    monkeypatch.setattr(worker, "_max_inflight", lambda: 1)
    monkeypatch.setattr(worker, "_IDLE_POLL_SECONDS", 30.0)
    await _run_dispatcher(monkeypatch, poll, run_job)
    assert started == ["crashes-first", "waits-behind"]


def _schema_drift() -> ProgrammingError:
    return ProgrammingError("SELECT", {}, SimpleNamespace(pgcode="42703"))


@pytest.mark.parametrize(
    "error, an_outage",
    [(_unreachable(), True), (_schema_drift(), False)],
    ids=["unreachable", "schema-drift"],
)
async def test_a_database_error_that_persists_logs_one_traceback_then_a_count(
    monkeypatch, caplog, error, an_outage
):
    """A persistent database error on the payload read left the row queued and
    logged a full traceback at every retry: up to 720 an hour per row. Only an
    unreachable database is remembered as an outage; schema drift is a bug the
    orphan sweep must not wait out."""
    reads: list[str] = []

    async def poll(fn):
        await asyncio.sleep(0.002)
        if fn is worker._queued_jobs:
            worker._LAST_DISPATCH_REPORT = 0.0  # every poll states its condition
            return [("db-down-row", 1)]
        return fn()

    def payload_read(job_id):
        reads.append(job_id)
        raise error

    monkeypatch.setattr(worker, "_durable_payload", payload_read)
    monkeypatch.setattr(worker, "_max_inflight", lambda: 2)
    monkeypatch.setattr(worker, "_IDLE_POLL_SECONDS", 0.01)
    monkeypatch.setattr(worker, "_LAST_DISPATCH_REPORT", 0.0)
    monkeypatch.setattr(worker, "_LAST_DB_FAILURE_AT", None)
    # On the virtual clock: three reads must happen, however slowly the host runs
    # (a real 0.3 s window saw only two under full-suite load and failed).
    with caplog.at_level(logging.INFO, logger=worker.logger.name):
        await _run_dispatcher_virtually(monkeypatch, poll, worker._run_job, until=lambda _: len(reads) >= 3)

    assert len(reads) >= 3, f"only {len(reads)} payload reads; the test proves nothing"
    tracebacks = [
        r for r in caplog.records if "plan_job_task_crashed" in r.getMessage() and r.exc_info
    ]
    assert len(tracebacks) == 1, f"{len(tracebacks)} tracebacks for {len(reads)} crashes"
    counted = sum(
        int(r.getMessage().rpartition("db_error_crashes=")[2])
        for r in caplog.records
        if "db_error_crashes=" in r.getMessage()
    )
    assert counted >= len(reads) - 1, "the crashes after the first were not counted"
    assert (worker._LAST_DB_FAILURE_AT is not None) is an_outage


@pytest.mark.parametrize(
    "error, cause",
    [(_unreachable(), "database_unreachable"), (ValueError("a bug in the loop"), None)],
    ids=["unreachable", "a-bug"],
)
async def test_a_failing_dispatcher_backs_off_and_traces_an_outage_once(
    monkeypatch, caplog, error, cause
):
    """A flat 1 s retry logged a traceback per failed poll through a whole
    outage and hammered a server answering 53300 (review M1). An outage is
    traced at most once a minute, the failures between counted into the next
    trace; an ordinary error is always traced."""
    polls = {"n": 0}

    async def poll(fn):
        polls["n"] += 1
        raise error

    async def never_runs(*, job_id, payload=None):
        raise AssertionError("nothing was polled")

    # Production's schedule and trace interval: six failed polls span 1+2+5+10+10 = 28 s of one outage.
    with caplog.at_level(logging.INFO, logger=worker.logger.name):
        virtual = await _run_dispatcher_virtually(
            monkeypatch, poll, never_runs, until=lambda v: len(v.pauses) >= 6
        )

    backoff = worker._DISPATCH_BACKOFF_S
    assert virtual.pauses[:5] == [*backoff, backoff[-1]][:5], f"no backoff: {virtual.pauses}"
    failed = [r for r in caplog.records if r.getMessage().startswith("plan_job_dispatch_failed")]
    traced = [r for r in failed if r.exc_info]
    if cause:
        assert len(failed) == len(traced) == 1, f"{len(failed)} lines through one outage"
        assert cause in traced[0].getMessage()
    else:
        # Every failure logs before its back-off pause, so the completed pauses count the handled failures.
        assert len(virtual.pauses) <= len(traced) <= len(virtual.pauses) + 1, "an ordinary error lost its traceback"


async def test_a_flapping_database_is_traced_at_most_once_per_interval(monkeypatch, caplog):
    """Production's 53300 mode: pooled connections keep working and only new
    connects are refused, so failed polls alternate with good ones. Every good
    pass ended the "outage", and every failed poll was traced (re-review M1
    probe: 16 tracebacks for 16 failures)."""
    polls = {"n": 0}

    async def poll(fn):
        polls["n"] += 1
        if polls["n"] % 2:
            raise OperationalError("SELECT 1", {}, SimpleNamespace(pgcode="53300"))
        return []

    async def never_runs(*, job_id, payload=None):
        raise AssertionError("nothing was polled")

    # Production's 1 s first back-off, 5 s idle poll and 60 s trace interval: every failed-then-good pair spans
    # 6 virtual seconds, so 3 minutes of flapping hold 30 failures and exactly one trace per started minute.
    with caplog.at_level(logging.INFO, logger=worker.logger.name):
        virtual = await _run_dispatcher_virtually(
            monkeypatch, poll, never_runs, until=lambda v: v.now - 1_000.0 >= 179.0
        )

    failures = (polls["n"] + 1) // 2
    traced = [
        r
        for r in caplog.records
        if r.getMessage().startswith("plan_job_dispatch_failed") and r.exc_info
    ]
    assert failures >= 29, f"only {failures} failures; the test proves nothing"
    assert len(traced) == 3, f"{len(traced)} tracebacks for {failures} failures in 3 minutes"
    counted = [int(r.getMessage().rpartition("untraced_since_last=")[2]) for r in traced]
    assert counted[0] == 0 and all(n > 0 for n in counted[1:]), counted


# ── Only an unreachable database is an outage (review Important 1) ──────────


@pytest.mark.parametrize(
    "error, an_outage",
    [
        (_unreachable(), True),
        (OperationalError("SELECT 1", {}, SimpleNamespace(pgcode="53300")), True),
        (sa_exc.TimeoutError("QueuePool limit of size 2 overflow 1 reached"), True),
        (sa_exc.DisconnectionError("disconnect detected"), True),
        (OperationalError("SELECT 1", {}, SimpleNamespace(pgcode="57014")), False),
        (_schema_drift(), False),
        (IntegrityError("INSERT", {}, SimpleNamespace(pgcode="23505")), False),
        (sa_exc.PendingRollbackError("roll back first"), False),
        (ValueError("a bug"), False),
    ],
    ids=[
        "no-sqlstate",
        "53300",
        "pool-timeout",
        "disconnection",
        "57014",
        "42703",
        "23505",
        "pending-rollback",
        "not-sqlalchemy",
    ],
)
def test_only_an_unreachable_database_is_remembered_as_an_outage(monkeypatch, error, an_outage):
    monkeypatch.setattr(worker, "_LAST_DB_FAILURE_AT", None)
    worker._note_db_failure(error)
    assert (worker._LAST_DB_FAILURE_AT is not None) is an_outage


def test_a_schema_drift_crash_is_not_a_database_outage(monkeypatch):
    """Review probe B: a 42703 crash was remembered as an outage, so a column
    one deploy dropped stopped every process adopting orphans."""
    monkeypatch.setattr(worker, "_LAST_DB_FAILURE_AT", None)
    worker._log_task_crash("drifted-job", _schema_drift())
    assert worker._LAST_DB_FAILURE_AT is None
    assert worker._db_quiet_for_staleness_window()


class _NoSession:
    def get_bind(self):
        return None

    def close(self):
        pass


def _outlasts_the_sweep_timeout():
    time.sleep(0.08)  # an executor thread stuck on the database
    return 0


def _a_bug():
    raise ValueError("a bug in the notice reconciler")


def _down():
    raise _unreachable()


@pytest.mark.parametrize(
    "notices, recovers_every_sweep",
    [(_a_bug, True), (_down, False), (_outlasts_the_sweep_timeout, True)],
    ids=["a-bug", "unreachable", "timed-out-db-reachable"],
)
async def test_only_a_sweep_that_cannot_reach_the_database_defers_orphan_recovery(
    monkeypatch, notices, recovers_every_sweep
):
    """Review probe A, at production's ratio scaled down: a sweep every 60 s
    against a 180 s window. A bug in a later step of the sweep deferred orphan
    recovery for good, in every process; only an outage may. A sweep that
    times out while the database answers (a saturated executor, a slow
    notices query) is no evidence of an outage either: the queue poll's own
    timeout notes a hung database on every pass."""
    from app.features.plan_generation.jobs import identity, recovery
    from app.services import generation_notifications

    calls = {"orphans": 0, "sweeps": 0}

    def orphans(session, **kwargs):
        calls["orphans"] += 1
        return SimpleNamespace(failed=[], resumed=[], left_alive=[])

    def reconcile(bind):
        calls["sweeps"] += 1
        return notices()

    monkeypatch.setattr(recovery, "recover_orphaned_jobs", orphans)
    monkeypatch.setattr(
        recovery,
        "recover_stuck_approvals",
        lambda session: SimpleNamespace(completed=[], released=[]),
    )
    monkeypatch.setattr(generation_notifications, "reconcile_completion_notices", reconcile)
    monkeypatch.setattr(worker, "SessionLocal", _NoSession)
    monkeypatch.setattr(worker, "_STUCK_SWEEP_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(worker, "_STUCK_SWEEP_TIMEOUT_SECONDS", 0.05)
    # THE WINDOW OUTLASTS THE TEST, SO THE OUTCOME IS NOT A RACE. A 30 ms window
    # against a 10 ms interval made "deferred" depend on the gap between two
    # sweeps: under a loaded host that gap passed 30 ms, the window elapsed, and
    # the second sweep recovered orphans again (orphans == 2). The claim is
    # "after an outage is noted, recovery waits for a window", not a ratio.
    monkeypatch.setattr(identity, "HEARTBEAT_STALE_SECONDS", 600)
    # The database last seen as reachable: no outage inherited from whatever
    # ran before, and none from this module's import-time boot guard.
    monkeypatch.setattr(worker, "_LAST_DB_FAILURE_AT", None)
    task = asyncio.create_task(worker._sweep_loop())
    deadline = time.monotonic() + 30
    while calls["sweeps"] < 5 and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert calls["sweeps"] >= 5, calls
    if recovers_every_sweep:
        # At least: a thread still in flight may have recovered, not yet reconciled.
        assert calls["orphans"] >= calls["sweeps"], calls
    else:
        assert calls["orphans"] == 1, calls


@pytest.mark.parametrize(
    "error, an_outage",
    [(_unreachable(), True), (ValueError("a bug"), False)],
    ids=["unreachable", "a-bug"],
)
async def test_a_failed_heartbeat_is_remembered_only_when_the_database_was_unreachable(
    monkeypatch, error, an_outage
):
    beats: list[str] = []

    class Repo:
        def __init__(self, session):
            pass

        async def heartbeat(self, *, job_id):
            beats.append(job_id)
            raise error

    monkeypatch.setattr(worker, "SqlJobRepo", Repo)
    monkeypatch.setattr(worker, "SessionLocal", _NoSession)
    monkeypatch.setattr(worker, "HEARTBEAT_INTERVAL_SECONDS", 0.01)
    task = asyncio.create_task(worker._heartbeat_loop("beating-job"))
    deadline = time.monotonic() + 30  # waits for a beat, not for a fixed 50 ms a loaded host may not grant
    while not beats and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert beats, "the heartbeat never beat"
    assert (worker._LAST_DB_FAILURE_AT is not None) is an_outage


# ── Boot, and the writes after the paid work (review Important 2, 3; M6) ───


def test_a_process_booting_right_after_a_long_outage_leaves_live_jobs_alone(db, monkeypatch):  # noqa: F811
    """After an outage past 180 s every live heartbeat is stale until its next
    beat. A process that booted in that gap re-queued those jobs, or failed
    them at MAX_ATTEMPTS, and they ran twice. A fresh process has not seen the
    database reachable for a window, so it leaves them to its sweep."""
    import importlib.util

    from fastapi.testclient import TestClient

    import app.main as main
    from app.features.plan_generation.jobs.recovery import MAX_ATTEMPTS

    # What a fresh process starts with: the module's own top level, run again.
    spec = importlib.util.spec_from_file_location("a_freshly_booted_worker", worker.__file__)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert not fresh._db_quiet_for_staleness_window(), "a fresh process trusts stale heartbeats"
    monkeypatch.setattr(worker, "_LAST_DB_FAILURE_AT", fresh._LAST_DB_FAILURE_AT)

    stale = HEARTBEAT_STALE_SECONDS + 20  # the outage ended 20 s after the window
    for job_id in ("watchdog-boot-live", "watchdog-boot-live-exhausted"):
        _seed(db, job_id, worker_id="host:1:alive", heartbeat_age_s=stale)
    db.query(PlanGenerationJob).filter(
        PlanGenerationJob.id == "watchdog-boot-live-exhausted"
    ).update({"attempt_count": MAX_ATTEMPTS}, synchronize_session=False)
    db.commit()

    with TestClient(main.app):
        pass

    db.expire_all()
    for job_id in ("watchdog-boot-live", "watchdog-boot-live-exhausted"):
        row = db.get(PlanGenerationJob, job_id)
        assert (row.status, row.worker_id) == ("running", "host:1:alive"), job_id


async def test_a_success_write_that_outlasts_the_outage_retry_is_retryable_and_rebuys_nothing(
    monkeypatch,
):
    """The plan was finished and mark_succeeded outlasted the outage retry. The
    generic handler recorded UNEXPECTED_ERROR, which is not retryable, and the
    doctor resubmitted the case and paid for all three layers again."""
    from app.features.plan_generation.infrastructure.candidate_checkpoint import reset_for_retry
    from app.services.generation_episode import class_for_code, public_failure
    from tests.features.plan_generation.jobs.test_displaced_worker_abandons_run import (
        _PAYLOAD,
        _FencedRepo,
        _good_outcome,
        _patch_worker,
    )

    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0, 0))
    calls: list = []

    class OutageAtTheSuccessWrite(_FencedRepo):
        async def mark_succeeded(self, *, job_id, result, evidence_ledger=None):
            async def unreachable():
                calls.append(("mark_succeeded", job_id))
                raise _unreachable()

            return await db_retry.retry_db_outage(unreachable, label="mark_succeeded")

    class Finishes:
        async def execute(self, cmd, *, job_id, report_progress=None):
            await report_progress("verify_complete_artifact")
            return _good_outcome()

    repo = OutageAtTheSuccessWrite({"status": "running", "owner": "worker-A"}, calls)
    _patch_worker(monkeypatch, repo, Finishes())
    await worker._run_job(job_id="job-outage-at-success", payload=dict(_PAYLOAD))

    assert [action for action, _ in calls].count("mark_succeeded") == 3, calls
    failed = [code for action, code in calls if action == "mark_failed"]
    assert failed == ["DATABASE_UNAVAILABLE"]
    assert class_for_code(failed[0]) == "transient"
    assert public_failure("failed", failed[0]) == ("technical", True)
    finished = {
        "llm:assess_patient_context:a": {"state": "complete", "attempts": 1},
        "llm:author_grounded_rehabilitation_plan:b": {"state": "complete", "attempts": 1},
        "llm:verify_complete_artifact:c": {"state": "complete", "attempts": 1},
    }
    _, resets, start = reset_for_retry(
        {"entries": finished}, error_code=failed[0], progress_step="verify_complete_artifact"
    )
    assert (resets, start) == ([], None), "the retry re-bought layers that had finished"


async def test_a_provider_error_raised_while_an_outage_was_handled_stays_unexpected(monkeypatch):
    """is_db_outage walks __context__, so a provider refusal raised inside an
    outage handler read as DATABASE_UNAVAILABLE, retryable, where the provider
    classification leaves it UNEXPECTED_ERROR (re-review Minor 4)."""
    from tests.features.plan_generation.jobs.test_displaced_worker_abandons_run import (
        _PAYLOAD,
        _FencedRepo,
        _patch_worker,
    )

    class RefusedRequest(Exception):
        status_code = 400

    RefusedRequest.__module__ = "openai"

    class RefusedWhileAnOutageWasHandled:
        async def execute(self, cmd, *, job_id, report_progress=None):
            try:
                raise _unreachable()
            except OperationalError:
                raise RefusedRequest("invalid request: the schema was refused")

    calls: list = []
    repo = _FencedRepo({"status": "running", "owner": "worker-A"}, calls)
    _patch_worker(monkeypatch, repo, RefusedWhileAnOutageWasHandled())
    await worker._run_job(job_id="job-refused-in-an-outage", payload=dict(_PAYLOAD))
    assert [code for action, code in calls if action == "mark_failed"] == ["UNEXPECTED_ERROR"]


async def test_a_success_whose_commit_landed_before_its_answer_was_lost_is_won(monkeypatch):
    """The first COMMIT reached the database and the connection dropped before
    its answer. The fenced retry matches nothing, because the row is already
    ours and succeeded, and the worker treated its own finished plan as fenced
    out: no success usage, no done line (review M6)."""
    import sqlite3

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import AiSuggestedExercise
    from app.services import generation_notifications

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            AiSuggestedExercise.__table__,
        ],
    )
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(
        PlanGenerationJob(
            id="landed-job",
            doctor_id=1,
            clinic_id=2,
            request_payload={},
            request_hash="landed",
            status="running",
            worker_id="worker-A",
            attempt_count=1,
        )
    )
    session.commit()
    monkeypatch.setattr(generation_notifications, "queue_completion_notices", lambda *a, **k: True)
    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0, 0))
    commit = engine.dialect.do_commit
    lost = {"answers": 1}

    def its_answer_is_lost(dbapi_connection):
        commit(dbapi_connection)
        if lost["answers"]:
            lost["answers"] -= 1
            raise sqlite3.OperationalError("server closed the connection unexpectedly")

    monkeypatch.setattr(engine.dialect, "do_commit", its_answer_is_lost)
    try:
        won = await SqlJobRepo(session).mark_succeeded(
            job_id="landed-job", result={"verdict": "proceed"}, worker_id="worker-A"
        )
        session.expire_all()
        status = session.get(PlanGenerationJob, "landed-job").status
    finally:
        session.close()
        engine.dispose()
    assert lost["answers"] == 0, "no answer was lost; the test proves nothing"
    assert status == "succeeded"
    assert won is True, "the worker's own landed success was read as fenced out"


# ── The retry's own bounds (review M2, M4) ──────────────────────────────────


async def test_no_test_waits_out_the_real_outage_budget():
    """tests/conftest.py zeroes the delays. An SQLite OperationalError carries
    no SQLSTATE, so it reads as an outage; it now fails at once, and the retry
    still makes every attempt."""
    attempts: list[int] = []

    async def down():
        attempts.append(1)
        raise _unreachable()

    started = time.monotonic()
    with pytest.raises(OperationalError):
        await db_retry.retry_db_outage(down, label="test")
    assert len(attempts) == len(db_retry._OUTAGE_DELAYS_S) + 1 > 1
    assert time.monotonic() - started < 1.0


@pytest.mark.parametrize(
    "attempt_s, attempts, gives_up_at_s",
    [(0.0, 9, 60.5), (0.2, 9, 62.3), (10.0, 5, 57.5)],
    ids=["refused-at-once", "53300-after-a-handshake", "dead-host"],
)
async def test_the_outage_retry_is_bounded_by_the_clock_connects_included(
    monkeypatch, attempt_s, attempts, gives_up_at_s
):
    """Nine attempts against a dead host each spent the 10 s connect timeout
    on top of the 60.5 s of delays: about 150 s, not a minute (review M4). The
    budget still lets a refusal that takes a TLS and SCRAM handshake, or waits
    in the executor, reach the schedule's ninth attempt (re-review Minor 2).
    On a virtual clock, with the production schedule."""
    clock = [0.0]

    async def sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(db_retry, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(db_retry, "asyncio", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0.5, 1.0, 2.0, 4.0, 8.0, 15.0, 15.0, 15.0))
    made: list[float] = []

    async def down():
        made.append(clock[0])
        clock[0] += attempt_s
        raise _unreachable()

    with pytest.raises(OperationalError):
        await db_retry.retry_db_outage(down, label="test")
    assert len(made) == attempts, f"{len(made)} attempts, started at {made}"
    assert clock[0] == pytest.approx(gives_up_at_s)


# ── What a deadline or a restart must not lose ──────────────────────────────


async def test_a_finished_search_keeps_its_audit_rows_when_its_checkpoint_write_is_cancelled():
    """The snapshot write can now wait out an outage, and the evidence deadline
    can cancel it there: the rows of a search that succeeded were dropped
    (review M3, ruling 2's sibling)."""
    from app.features.plan_generation.application.ports import EvidenceQuery
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        CheckpointEvidenceRetriever,
    )
    from app.features.plan_generation.infrastructure.evidence_retriever import record_call_audit
    from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint

    class Searches:
        async def retrieve(self, query):
            record_call_audit({"query_id": query.query_id, "latency_ms": 12})
            return []

    class WaitsOutAnOutage(MemoryCheckpoint):
        async def write(self, key, value):
            await asyncio.Event().wait()

    retriever = CheckpointEvidenceRetriever(Searches(), WaitsOutAnOutage())
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await retriever.retrieve(
                EvidenceQuery(condition="stroke", intervention="gait", query_id="Q2")
            )
    assert retriever.query_audit == [{"query_id": "Q2", "latency_ms": 12}]


async def test_a_retrieval_cancelled_at_its_deadline_keeps_its_audit_rows():
    from app.features.plan_generation.application.ports import EvidenceQuery
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        CheckpointEvidenceRetriever,
    )
    from app.features.plan_generation.infrastructure.evidence_retriever import record_call_audit
    from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint

    class SearchesThenHangs:
        async def retrieve(self, query):
            record_call_audit({"query_id": query.query_id, "latency_ms": 12})
            await asyncio.Event().wait()

    retriever = CheckpointEvidenceRetriever(SearchesThenHangs(), MemoryCheckpoint())
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await retriever.retrieve(
                EvidenceQuery(condition="stroke", intervention="gait", query_id="Q1")
            )
    assert retriever.query_audit == [{"query_id": "Q1", "latency_ms": 12}]


async def test_a_death_before_an_unsafe_redispatch_keeps_the_unknown_request():
    """No intermediate marker rewrite may authorize a second paid dispatch."""
    from copy import deepcopy
    from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider, PendingDispatchUnresolved
    from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint, SequenceProvider, response
    store=MemoryCheckpoint()
    provider=SequenceProvider(asyncio.CancelledError(),response())
    with pytest.raises(asyncio.CancelledError):
        await CandidateRecoveryProvider(provider,store).call_with_tool(request())
    original=deepcopy(store.entries)
    async def forbidden_rewrite(key,value):
        raise AssertionError("An uncertain dispatch must not be rewritten as a fresh attempt")
    store.write=forbidden_rewrite
    for _ in range(2):
        with pytest.raises(PendingDispatchUnresolved):
            await CandidateRecoveryProvider(provider,store).call_with_tool(request())
    assert len(provider.requests)==1
    assert store.entries==original
    assert not [key for key in store.entries if key.startswith("retry:")]


async def test_an_outage_a_timed_out_sweep_meets_is_still_remembered(monkeypatch):
    """The sweep's thread outlives its `wait_for`. When it then hit an unreachable
    database, the exception went to a future nobody awaited, the outage was never
    noted, and the next sweep adopted orphans as if the database were healthy:
    {'orphans': 2} under a loaded host (2026-09-26). The evidence is recorded
    where it happens, in the sweep, whoever is still waiting for it."""
    from app.features.plan_generation.jobs import recovery
    from app.services import generation_notifications

    reached = threading.Event()

    def reconcile(bind):
        time.sleep(0.15)  # past the sweep timeout below
        reached.set()
        raise _unreachable()

    monkeypatch.setattr(
        recovery,
        "recover_orphaned_jobs",
        lambda session, **kwargs: SimpleNamespace(failed=[], resumed=[], left_alive=[]),
    )
    monkeypatch.setattr(
        recovery,
        "recover_stuck_approvals",
        lambda session: SimpleNamespace(completed=[], released=[]),
    )
    monkeypatch.setattr(generation_notifications, "reconcile_completion_notices", reconcile)
    monkeypatch.setattr(worker, "SessionLocal", _NoSession)
    monkeypatch.setattr(worker, "_STUCK_SWEEP_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(worker, "_STUCK_SWEEP_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(worker, "_LAST_DB_FAILURE_AT", None)
    task = asyncio.create_task(worker._sweep_loop())
    try:
        assert await asyncio.to_thread(reached.wait, 30)
        deadline = time.monotonic() + 5
        while worker._LAST_DB_FAILURE_AT is None and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert worker._LAST_DB_FAILURE_AT is not None
