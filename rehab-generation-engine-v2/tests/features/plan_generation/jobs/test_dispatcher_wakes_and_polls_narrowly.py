"""The dispatcher reads ids, not encrypted rows; refills a freed slot at once;
idles at one poll per five seconds; and derives its ceiling from the pool
(durability review F3, A-DB-3)."""

from __future__ import annotations

from app.features.plan_generation.application import dispatch_budget
import asyncio
import re
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import event, text
from sqlalchemy import exc as sa_exc

from app.db.database import SessionLocal, engine
from app.features.plan_generation.jobs import worker
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables


@pytest.fixture(autouse=True)
def _fresh_dispatcher_state(monkeypatch):
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    monkeypatch.setattr(worker, "_NEXT_EXPIRY_POLL", None)
    for registry in (worker._DISPATCHED_IDS, worker._INFLIGHT_BY_CLINIC, worker._TASK_BY_JOB):
        registry.clear()
    worker._INFLIGHT_TASKS.clear()
    yield
    for registry in (worker._DISPATCHED_IDS, worker._INFLIGHT_BY_CLINIC, worker._TASK_BY_JOB):
        registry.clear()
    worker._INFLIGHT_TASKS.clear()


async def _run_loop_for(seconds: float) -> None:
    task = asyncio.create_task(worker._dispatcher_loop())
    try:
        await asyncio.sleep(seconds)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


def test_the_queue_poll_reads_ids_and_tenants_not_encrypted_rows():
    create_tables(engine, [PlanGenerationJob.__table__])
    with SessionLocal() as db:
        seed(db, clinics=[4], users=[1])
        db.commit()
        db.add(
            PlanGenerationJob(
                id="narrow-poll",
                doctor_id=1,
                clinic_id=4,
                request_payload={"case_history_text": "x"},
                request_hash="narrow",
                status="queued",
            )
        )
        db.commit()
    statements: list[str] = []

    def listener(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", listener)
    try:
        polled = worker._queued_jobs()
    finally:
        event.remove(engine, "before_cursor_execute", listener)
        with SessionLocal() as db:
            db.query(PlanGenerationJob).filter(PlanGenerationJob.id == "narrow-poll").delete()
            db.commit()
    assert ("narrow-poll", 4) in polled
    select = next(statement for statement in statements
                  if "plan_generation_jobs.clinic_id AS" in statement and "row_number()" in statement)
    outer_columns = re.match(r"\s*SELECT\s+(.*?)\s+FROM\s", select, re.S).group(1)
    assert [column.split(" AS ")[0].strip() for column in outer_columns.split(",")] == [
        "plan_generation_jobs.id",
        "plan_generation_jobs.clinic_id",
    ], f"the poll selects more than (id, clinic_id): {outer_columns}"
    for encrypted in (
        "request_payload",
        "result_json",
        "candidate_checkpoint_json",
        "failure_trace_json",
        "original_result_json",
    ):
        assert all(encrypted not in statement for statement in statements), f"the idle poll loads {encrypted}"


@pytest.mark.asyncio
async def test_a_finished_generation_frees_its_slot_without_waiting_for_the_idle_poll(monkeypatch):
    queue = ["first", "second"]
    started: list[str] = []
    second_started = asyncio.Event()

    async def poll(fn):
        return [(job_id, 1) for job_id in queue]

    async def quick_job(*, job_id, payload=None):
        started.append(job_id)
        queue.remove(job_id)
        if job_id == "second":
            second_started.set()

    monkeypatch.setattr(worker, "db_in_thread", poll)
    monkeypatch.setattr(worker, "_run_job", quick_job)
    monkeypatch.setattr(worker, "_max_inflight", lambda: 1)
    monkeypatch.setattr(worker, "_IDLE_POLL_SECONDS", 30.0)
    task = asyncio.create_task(worker._dispatcher_loop())
    try:
        await asyncio.wait_for(second_started.wait(), timeout=2.0)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert started == ["first", "second"], "the freed slot waited for the 30 s idle poll"


@pytest.mark.asyncio
async def test_a_wake_that_lands_during_the_poll_is_not_lost(monkeypatch):
    """An enqueue or a finished job while the poll is in flight must still
    trigger the next poll; clearing the wake after the poll dropped it, and the
    job waited a whole idle interval."""
    polls: list[int] = []

    async def poll(fn):
        polls.append(len(polls))
        if len(polls) == 1:
            worker._DISPATCH_WAKE.set()
        return []

    monkeypatch.setattr(worker, "db_in_thread", poll)
    monkeypatch.setattr(worker, "_IDLE_POLL_SECONDS", 30.0)
    await _run_loop_for(0.3)
    assert len(polls) == 2, "a wake set during the poll waited for the 30 s idle poll"


@pytest.mark.asyncio
@pytest.mark.parametrize("resumed, wakes", [([], False), (["requeued-job"], True)])
async def test_a_sweep_that_requeues_a_job_wakes_the_dispatcher(monkeypatch, resumed, wakes):
    """The dispatch loop no longer runs the sweep, so a job the sweep re-queues
    is claimed promptly only because the sweep wakes the loop."""

    async def run_inline(fn):
        return fn()

    swept = {
        "resumed": resumed,
        "failed": [],
        "approvals_completed": [],
        "approvals_released": [],
        "notices_recovered": 0,
        "notices_deferred": 0,
    }
    monkeypatch.setattr(worker, "db_in_thread", run_inline)
    monkeypatch.setattr(worker, "_sweep_stuck_jobs", lambda: swept)
    monkeypatch.setattr(worker, "_STUCK_SWEEP_INTERVAL_SECONDS", 0.01)
    task = asyncio.create_task(worker._sweep_loop())
    try:
        await asyncio.sleep(0.05)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert worker._DISPATCH_WAKE.is_set() is wakes


@pytest.mark.asyncio
async def test_stopping_the_dispatcher_ends_both_loops(monkeypatch):
    """Shutdown stops claiming before it drains: nothing may be claimed after
    the in-flight jobs are cancelled and released."""

    async def empty(fn):
        return []

    monkeypatch.setattr(worker, "db_in_thread", empty)
    monkeypatch.setattr(worker, "_DISPATCHER_TASK", None)
    monkeypatch.setattr(worker, "_SWEEP_TASK", None)
    worker.start_job_dispatcher()
    loops = (worker._DISPATCHER_TASK, worker._SWEEP_TASK)
    await asyncio.sleep(0.02)
    await worker.stop_job_dispatcher()
    assert all(loop.cancelled() for loop in loops)


@pytest.mark.asyncio
async def test_an_idle_dispatcher_polls_at_most_once_per_five_seconds(monkeypatch):
    polls: list[float] = []

    async def empty(fn):
        polls.append(time.monotonic())
        return []

    monkeypatch.setattr(worker, "db_in_thread", empty)
    await _run_loop_for(1.3)
    assert len(polls) == 1, f"an idle loop polled {len(polls)} times in 1.3 s"
    assert worker._IDLE_POLL_SECONDS == 5.0


def test_the_inflight_ceiling_is_one_below_the_process_pool(monkeypatch):
    for name, value in {
        "DB_MAX_CONNECTIONS": "50",
        "DB_SERVER_RESERVED_CONNECTIONS": "15",
        "DB_POOL_MAX_PER_PROCESS": "3",
        "DB_EXPECTED_PROCESSES": "4",
        "RATE_LIMIT_BACKEND": "postgres",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        "app.core.config.get_settings", lambda: SimpleNamespace(PLAN_GENERATION_MAX_INFLIGHT=6)
    )
    assert worker._max_inflight() == 2, "six generations against a three-connection pool"
    monkeypatch.setattr(
        "app.core.config.get_settings", lambda: SimpleNamespace(PLAN_GENERATION_MAX_INFLIGHT=1)
    )
    assert worker._max_inflight() == 1


def _seed_queued(
    job_id: str, *, clinic_id: int = 1, status: str = "queued", age_s: float = 0.0
) -> None:
    create_tables(
        engine, [PlanGenerationJob.__table__, PlanGenerationEvent.__table__]
    )
    with SessionLocal() as db:
        seed(db, clinics=[clinic_id], users=[1])
        db.commit()
        db.add(
            PlanGenerationJob(
                id=job_id,
                doctor_id=1,
                clinic_id=clinic_id,
                request_payload={"case_history_text": "x"},
                request_hash=f"h-{job_id}",
                status=status,
                worker_id="another-process" if status == "running" else None,
                created_at=datetime.now(timezone.utc) - timedelta(seconds=age_s),
            )
        )
        db.commit()


def _delete_clinics(*clinic_ids: int) -> None:
    with SessionLocal() as db:
        db.query(PlanGenerationJob).filter(PlanGenerationJob.clinic_id.in_(clinic_ids)).delete(
            synchronize_session=False
        )
        db.commit()


# Clinics used only by the fairness tests, so their rows cannot meet another test's.
_BUSY, _IDLE, _ALONE = 71301, 71302, 71303


def test_a_clinic_with_running_work_yields_the_next_slot_to_one_with_none():
    """Fleet fairness at production's pool shape, where the per-clinic cap
    (min(3, ceiling 2)) never binds: the rank counts a clinic's RUNNING jobs, so
    a newer job from an idle clinic is polled ahead of a busy clinic's backlog."""
    for i in range(2):
        _seed_queued(f"fair-busy-running-{i}", clinic_id=_BUSY, status="running", age_s=120)
    for i in range(3):
        _seed_queued(f"fair-busy-queued-{i}", clinic_id=_BUSY, age_s=60 - i)
    _seed_queued("fair-idle-queued", clinic_id=_IDLE, age_s=10)
    try:
        polled = [job for job in worker._queued_jobs() if job[1] in (_BUSY, _IDLE)]
    finally:
        _delete_clinics(_BUSY, _IDLE)
    assert polled[0] == ("fair-idle-queued", _IDLE), f"the busy clinic went first: {polled}"
    assert [job_id for job_id, _ in polled[1:]] == [f"fair-busy-queued-{i}" for i in range(3)]


@pytest.mark.asyncio
async def test_one_clinic_alone_uses_every_free_slot(monkeypatch):
    """Work-conserving: a clinic with running work elsewhere is ranked later,
    never skipped, so with no one else waiting it still fills the process."""
    _seed_queued("alone-running", clinic_id=_ALONE, status="running", age_s=120)
    for i in range(3):
        _seed_queued(f"alone-queued-{i}", clinic_id=_ALONE, age_s=60 - i)
    started: list[str] = []

    async def this_clinics_poll(fn):
        return [job for job in fn() if job[1] == _ALONE]

    async def never_finishes(*, job_id, payload=None):
        started.append(job_id)
        await asyncio.Event().wait()

    monkeypatch.setattr(worker, "db_in_thread", this_clinics_poll)
    monkeypatch.setattr(worker, "_run_job", never_finishes)
    monkeypatch.setattr(worker, "_max_inflight", lambda: 2)  # production's ceiling
    try:
        await _run_loop_for(0.2)
    finally:
        for task in list(worker._INFLIGHT_TASKS):
            task.cancel()
        await asyncio.gather(*list(worker._INFLIGHT_TASKS), return_exceptions=True)
        _delete_clinics(_ALONE)
    assert started == ["alone-queued-0", "alone-queued-1"]


def _take_row(job_id: str) -> tuple:
    """Read the row's outcome, then delete it and its events."""
    with SessionLocal() as db:
        row = db.get(PlanGenerationJob, job_id)
        outcome = (row.status, row.error_code, row.failure_class)
        db.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id == job_id).delete()
        db.delete(row)
        db.commit()
    return outcome


async def _dispatch_a_row_whose_payload_read_raises(
    monkeypatch, job_id, error, *, honour_backoff: bool = False
) -> list[str]:
    """The review's probe: the poll keeps returning the row, and every payload
    read raises. Idle poll 30 s, so only a wake can cause a second read.

    `honour_backoff` keeps the one filter the real poll applies to a queued,
    unclaimed row: a row waiting out its backoff (ai_service_wait.not_yet_due)
    is not handed out."""
    reads: list[str] = []

    async def fake_db_in_thread(fn):
        await asyncio.sleep(0.002)  # one executor hop and a DB round trip
        if fn is worker._queued_jobs:
            if honour_backoff:
                from app.features.plan_generation.jobs.ai_service_wait import not_yet_due

                with SessionLocal() as db:
                    if job_id in not_yet_due(db, [job_id]):
                        return []
            return [(job_id, 1)]
        return fn()

    def payload_read(read_id):
        reads.append(read_id)
        raise error

    monkeypatch.setattr(worker, "db_in_thread", fake_db_in_thread)
    monkeypatch.setattr(worker, "_durable_payload", payload_read)
    monkeypatch.setattr(worker, "_max_inflight", lambda: 2)
    monkeypatch.setattr(worker, "_IDLE_POLL_SECONDS", 30.0)
    await _run_loop_for(0.3)
    await asyncio.gather(*list(worker._INFLIGHT_TASKS), return_exceptions=True)
    return reads


@pytest.mark.asyncio
async def test_a_row_whose_payload_cannot_be_read_is_held_once_not_redispatched(
    monkeypatch, caplog
):
    """Review probe: the read runs before the claim, so its failure left the row
    queued and the completion wake re-dispatched it at once (90 reads in 0.5 s).

    NEVER-FAIL d29: the row is no longer failed. It is held for the operator on
    its backoff, so the wake that follows finds nothing due: one read."""
    _seed_queued("unreadable-row")
    try:
        reads = await _dispatch_a_row_whose_payload_read_raises(
            monkeypatch,
            "unreadable-row",
            ValueError("request_payload cannot be decrypted"),
            honour_backoff=True,
        )
    finally:
        outcome = _take_row("unreadable-row")
    assert reads == ["unreadable-row"], f"{len(reads)} payload reads in 0.3 s"
    assert outcome == ("queued", None, None)
    assert "cause=JOB_PAYLOAD_UNREADABLE" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "blip",
    [
        sa_exc.OperationalError("SELECT request_payload", {}, Exception("connection reset")),
        # A pool squeeze: raised by QueuePool itself, not by the driver, so it
        # is a SQLAlchemyError but not a DBAPIError.
        sa_exc.TimeoutError(
            "QueuePool limit of size 2 overflow 1 reached, connection timed out, timeout 30.00"
        ),
        sa_exc.PendingRollbackError("This Session's transaction has been rolled back"),
    ],
    ids=["driver-error", "pool-timeout", "pending-rollback"],
)
async def test_a_database_error_on_the_payload_read_leaves_the_row_queued(monkeypatch, blip):
    """The database, not the row: a connection blip or a pool squeeze must not
    fail a doctor's job for good. It stays queued and the next idle poll tries
    again."""
    _seed_queued("db-blip-row")
    try:
        reads = await _dispatch_a_row_whose_payload_read_raises(monkeypatch, "db-blip-row", blip)
    finally:
        outcome = _take_row("db-blip-row")
    assert reads == ["db-blip-row"], f"{len(reads)} payload reads in 0.3 s"
    assert outcome == ("queued", None, None)


def test_an_undecryptable_payload_is_not_mistaken_for_a_database_error():
    """What the carve-out above relies on: a payload that cannot be decrypted
    raises from the column type, not as a SQLAlchemyError, so it is held for
    the operator (NEVER-FAIL d29), not left to the next idle poll."""
    _seed_queued("corrupt-payload")
    try:
        with SessionLocal() as db:
            db.execute(
                text("UPDATE plan_generation_jobs SET request_payload = 'x' WHERE id = :id"),
                {"id": "corrupt-payload"},
            )
            db.commit()
        with pytest.raises(Exception) as raised:
            worker._durable_payload("corrupt-payload")
    finally:
        with SessionLocal() as db:
            db.execute(
                text("DELETE FROM plan_generation_jobs WHERE id = :id"), {"id": "corrupt-payload"}
            )
            db.commit()
    assert not isinstance(raised.value, sa_exc.SQLAlchemyError)


@pytest.mark.asyncio
async def test_a_started_job_reads_only_its_own_payload(monkeypatch):
    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        worker,
        "_durable_payload",
        lambda job_id: {**_REQUEST, "__trace_context": {}},
    )

    async def inner(*, job_id, payload):
        seen.append((job_id, payload))

    monkeypatch.setattr(worker, "_run_job_inner", inner)
    _seed_queued("payload-job")
    try:
        await worker._run_job(job_id="payload-job")
    finally:
        _take_row("payload-job")
    assert len(seen) == 1 and seen[0][0] == "payload-job"
    payload = dict(seen[0][1])
    deadline = datetime.fromisoformat(payload.pop("generation_deadline_at"))
    assert datetime.now(timezone.utc) < deadline < datetime.now(timezone.utc) + timedelta(seconds=dispatch_budget.GENERATION_DEADLINE_SECONDS)
    assert payload == _REQUEST


# A request this build can run: it is validated before the claim (ledger OM-13).
_REQUEST = {
    "doctor_id": 1,
    "clinic_id": 1,
    "case_history_text": "x " * 20,
    "output_language": "en",
}

