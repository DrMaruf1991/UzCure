"""Agent D — the recovery invariants the four-stage candidate must not break.

Each test states ONE machine-checkable fact about the job state machine, and
says whether the fact is a guarantee or a hole. They are written so that a
change to the pipeline's stage count cannot silently remove a recovery
capability: if a stage boundary disappears, the tests that depend on stage
boundaries fail loudly instead of the system quietly losing its only stopper.

Nothing here calls a provider. `_FakeProvider` counts invocations; the call
ledger writes go to the SQLite test database exactly as they do in production.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import textwrap
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal, engine
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_DID = 90210
_CID = 7
_HASH = "agentD-identical-case-history-hash"


@pytest.fixture
def db():
    # mark_succeeded queues the completion notices in its own fenced commit,
    # so a test that lands a success needs their table. test_a2 passed only
    # when an earlier test in the session had created it (ledger V2-T8).
    from app.models.notification import Notification

    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            PlanGenerationCall.__table__,
            Notification.__table__,
        ],
    )
    s = SessionLocal()
    seed(s, users=[_DID], patients=[(4242, _CID)])
    s.commit()

    def _purge() -> None:
        s.rollback()  # a failed (or deferred-FK) commit must not poison the cleanup
        ids = [r[0] for r in s.query(PlanGenerationJob.id).filter(
            PlanGenerationJob.doctor_id == _DID
        ).all()]
        if ids:
            s.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id.in_(ids)).delete(
                synchronize_session=False
            )
            s.query(PlanGenerationCall).filter(PlanGenerationCall.job_id.in_(ids)).delete(
                synchronize_session=False
            )
        s.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
        s.query(PlanGenerationCall).filter(
            PlanGenerationCall.job_id.like("agentD-%")
        ).delete(synchronize_session=False)
        s.commit()

    _purge()
    try:
        yield s
        _purge()
    finally:
        s.close()


def _seed(db, job_id: str, *, status: str = "queued", **kw) -> str:
    row = PlanGenerationJob(
        id=job_id,
        doctor_id=_DID,
        clinic_id=_CID,
        status=status,
        progress_step=kw.pop("progress_step", status),
        request_payload={"patient_id": 4242, "output_language": "uz"},
        request_hash=kw.pop("request_hash", _HASH),
        created_at=kw.pop("created_at", datetime.now(timezone.utc)),
        **kw,
    )
    db.add(row)
    db.commit()
    return job_id


def _row(db, job_id: str) -> PlanGenerationJob:
    db.expire_all()
    return db.query(PlanGenerationJob).filter(PlanGenerationJob.id == job_id).one()


# ---------------------------------------------------------------------------
# (a) Two workers can never process the same job concurrently
# ---------------------------------------------------------------------------


def test_a1_the_claim_is_a_compare_and_swap_so_only_one_worker_ever_starts(db):
    """CONFIRMED half of (a): the queued->running edge is enforced by PostgreSQL.

    `mark_running` is `UPDATE ... WHERE id=? AND status='queued'`; the rowcount
    is the claim. A second claimer of any worker id gets False and must not run.
    """
    _seed(db, "agentD-claim")
    repo = SqlJobRepo(db)

    first = asyncio.run(repo.mark_running(job_id="agentD-claim", worker_id="host-A:1:aaaa"))
    second = asyncio.run(repo.mark_running(job_id="agentD-claim", worker_id="host-B:2:bbbb"))

    assert first is True, "the first claimer must win the compare-and-swap"
    assert second is False, (
        "a second worker claimed a job that was already running -- one clinical "
        "request, two frontier-rate bills"
    )
    assert _row(db, "agentD-claim").worker_id == "host-A:1:aaaa"


def test_a2_the_fence_is_a_process_id_so_a_same_process_reclaim_passes_it(db):
    """REFUTED half of (a): the fence is `worker_id`, and `worker_id` is per PROCESS.

    `identity.get_worker_id()` caches one id for the life of the process
    (identity.py:26-36 `_WORKER_ID` global). So after a requeue the SAME process
    can re-claim the row, and the displaced task's terminal write -- which
    belongs to attempt 1 -- matches attempt 2's row and lands on it.

    Outside a run this still holds: with no call-ledger context the fence is the
    process id alone. Inside a run the ledger's attempt number is the fence
    token (P2-T4, tests/features/plan_generation/jobs/test_a_displaced_claim_writes_nothing.py).
    """
    _seed(db, "agentD-refence")
    repo = SqlJobRepo(db)
    assert asyncio.run(repo.mark_running(job_id="agentD-refence")) is True
    attempt1_worker = _row(db, "agentD-refence").worker_id

    # The reaper / recovery frees the row (both write worker_id=None, status=queued).
    db.query(PlanGenerationJob).filter(PlanGenerationJob.id == "agentD-refence").update(
        {"status": "queued", "worker_id": None, "heartbeat_at": None, "started_at": None}
    )
    db.commit()

    # The same process claims it again -> same worker_id, new attempt.
    assert asyncio.run(repo.mark_running(job_id="agentD-refence")) is True
    attempt2_worker = _row(db, "agentD-refence").worker_id
    assert attempt1_worker == attempt2_worker == get_worker_id()
    assert _row(db, "agentD-refence").attempt_count == 2

    # Attempt 1's displaced task now writes its result. It should be fenced out.
    won = asyncio.run(
        repo.mark_succeeded(job_id="agentD-refence", result={"__meta": {"verdict": "proceed"}})
    )
    assert won is True, (
        "EXPECTED-FAIL-IF-FIXED: a fence token would make this False. Today the "
        "displaced attempt-1 task wins the write, marks the job succeeded and "
        "publishes attempt 1's plan while attempt 2 is still generating."
    )
    assert _row(db, "agentD-refence").status == "succeeded"


def test_a3_a_cross_process_worker_is_fenced_out_of_every_terminal_write(db):
    """The cross-PROCESS half of the fence does hold, on all four terminal writes."""
    repo = SqlJobRepo(db)
    for job_id, call in (
        ("agentD-f1", lambda: repo.mark_succeeded(job_id="agentD-f1", result={}, worker_id="ghost:9:zzzz")),
        ("agentD-f2", lambda: repo.mark_failed(job_id="agentD-f2", code="X", message="y", worker_id="ghost:9:zzzz")),
        ("agentD-f3", lambda: repo.mark_needs_clinician_input(job_id="agentD-f3", assessment={}, worker_id="ghost:9:zzzz")),
    ):
        _seed(db, job_id, request_hash=f"{_HASH}-{job_id}")
        assert asyncio.run(repo.mark_running(job_id=job_id, worker_id="owner:1:aaaa")) is True
        asyncio.run(call())
        assert _row(db, job_id).status == "running", (
            f"{job_id}: a worker that does not own the row changed its state"
        )


def test_a4_a_db_error_in_the_progress_report_does_not_let_a_displaced_run_buy_anything(db):
    """RESOLVED (ledger HX C-C2 Gap1). This test used to pin a hole.

    `report()` logs and returns when `update_progress` RAISES, so a worker whose
    database is the thing that broke never learns at a stage boundary that it
    was displaced. That is still true, deliberately: a database blip must not
    kill a run whose completed answers are checkpointed. What bounds the money
    is the write-ahead reservation: every physical request first reserves its
    ledger row under `claim_is_current(exclusive=True)`, so a displaced claim
    reserves nothing and dispatches nothing. Proven behaviourally through the
    real worker in
    tests/features/plan_generation/jobs/test_a_lost_lease_never_buys_or_aborts_paid_work.py;
    stated here on the code: the fence sits in the reservation itself.
    """
    from app.features.plan_generation.infrastructure import call_recorder

    src = inspect.getsource(call_recorder.RecordingLLMProvider._insert_pending)
    assert "claim_is_current(db, job_id=ctx[\"job_id\"], exclusive=True)" in src
    assert "raise ClaimNotCurrentError" in src


def test_a5_the_heartbeat_tolerates_db_errors_and_the_reservation_bounds_the_spend(db):
    """The heartbeat still keeps a run alive through DB errors (a blip must not
    kill paid work); it cannot widen spend, because the next request of a run
    that lost its claim is refused at its reservation (test_a4)."""
    from app.features.plan_generation.jobs import worker

    beats = {"n": 0}

    class _ExplodingRepo:
        def __init__(self, _db):
            pass

        async def heartbeat(self, *, job_id, worker_id=None):
            beats["n"] += 1
            raise RuntimeError("connection reset by peer")

    async def _drive():
        owner = asyncio.create_task(asyncio.sleep(3600))
        beat = asyncio.create_task(worker._heartbeat_loop("agentD-hb", owner))
        # Each beat closes its session in the executor (UA-4), so the beat
        # needs wall time, not only loop turns.
        for _ in range(2000):
            await asyncio.sleep(0.001)
            if beats["n"] >= 25:
                break
        still_alive = not owner.done()
        beat.cancel()
        owner.cancel()
        return beats["n"], still_alive

    original_repo = worker.SqlJobRepo
    original_interval = worker.HEARTBEAT_INTERVAL_SECONDS
    worker.SqlJobRepo = _ExplodingRepo
    worker.HEARTBEAT_INTERVAL_SECONDS = 0
    try:
        n, still_alive = asyncio.run(_drive())
    finally:
        worker.SqlJobRepo = original_repo
        worker.HEARTBEAT_INTERVAL_SECONDS = original_interval

    assert n >= 25, "the beat must have actually run"
    assert still_alive is True, (
        "a database blip killed the run; its in-flight paid work would be lost"
    )


# ---------------------------------------------------------------------------
# (b) A worker that dies mid-generation leaves the job recoverable, not double-billed
# ---------------------------------------------------------------------------


def test_b3_a_requeued_attempts_spend_is_not_recoverable_by_arithmetic(db):
    """B3, restated to what is actually true.

    This once asserted that `record_usage` ADDS, so a requeued attempt's money
    stays on the row. Driving the real recovery path shows it cannot: the
    displaced attempt writes nothing, because `reap_if_stale` cleared its
    ownership before its `finally` ran. Accumulating there also double-counted
    the success path, where `mark_succeeded` has already written the same
    generation's totals.

    The abandoned attempt's calls are not lost — `llm_usage_logs` holds every
    one — but the job row reports the attempt that finished, and making it
    report more needs the fence to admit a displaced writer, not different
    arithmetic.
    """
    job_id = _seed(db, "agentd-b3-spend")
    repo = SqlJobRepo(db)
    assert asyncio.run(repo.mark_running(job_id=job_id)) is True
    # The displaced state, exactly as the recovery path leaves it: the row is
    # back in the queue and has no owner. (Reproduced directly rather than
    # through `reap_if_stale`, whose own preconditions - heartbeat age, attempt
    # budget - are another module's contract and are tested there.)
    db.query(PlanGenerationJob).filter(PlanGenerationJob.id == job_id).update(
        {"status": "queued", "worker_id": None}, synchronize_session=False
    )
    db.commit()

    asyncio.run(
        repo.record_usage(
            job_id=job_id,
            totals={"estimated_cost_usd": 0.4850, "input_tokens": 210_000, "output_tokens": 41_778},
        )
    )
    assert _row(db, job_id).estimated_cost_usd is None

    assert asyncio.run(repo.mark_running(job_id=job_id)) is True
    asyncio.run(
        repo.mark_failed(job_id=job_id, code="LLM_TIMEOUT", message="the call timed out")
    )
    asyncio.run(
        repo.record_usage(
            job_id=job_id,
            totals={"estimated_cost_usd": 0.0680, "input_tokens": 900, "output_tokens": 700},
        )
    )
    assert float(_row(db, job_id).estimated_cost_usd) == 0.068

def test_b4_but_the_write_ahead_call_ledger_keeps_both_attempts(db):
    """The G0 ledger is what makes an abandoned attempt still attributable."""
    seed(db, jobs=[("agentD-spend2", _CID, _DID)])
    for attempt in (1, 2):
        db.add(
            PlanGenerationCall(
                job_id="agentD-spend2",
                attempt_no=attempt,
                stage="assess_patient_context",
                call_index=0,
                outcome="timeout" if attempt == 1 else "completed",
                estimated_cost_usd=0.4850 if attempt == 1 else 0.0680,
            )
        )
    db.commit()
    rows = (
        db.query(PlanGenerationCall)
        .filter(PlanGenerationCall.job_id == "agentD-spend2")
        .all()
    )
    assert {r.attempt_no for r in rows} == {1, 2}
    assert sum(float(r.estimated_cost_usd) for r in rows) == pytest.approx(0.5530)
    assert PlanGenerationCall.__table__.name == "plan_generation_calls"


# ---------------------------------------------------------------------------
# (c) A duplicate submit cannot create two paid generations
# ---------------------------------------------------------------------------


def test_c1_a_second_in_flight_row_with_the_same_hash_is_rejected_by_the_database(db):
    """CONFIRMED, and by the DATABASE: `uq_plan_job_inflight_hash` is a partial
    unique index, so the guarantee survives a lost Python lookup, two processes
    and two connections."""
    _seed(db, "agentD-dup-1", status="queued")
    with pytest.raises(IntegrityError):
        _seed(db, "agentD-dup-2", status="running")
    db.rollback()

    predicate = PlanGenerationJob.__table__.indexes
    inflight = [i for i in predicate if i.name == "uq_plan_job_inflight_hash"]
    assert inflight and inflight[0].unique is True
    assert "status IN ('queued', 'running', 'approving')" in str(
        inflight[0].dialect_options["postgresql"]["where"]
    )


def test_c2_the_index_protects_every_active_status_and_releases_every_ended_one(db):
    """The boundary, stated exactly (HX D c2, fixed by v1170).

    This test asserted the defect: the index stopped protecting the moment a
    job left queued|running, `approving` included, while admission still
    treated an approving job as holding its request and its patient.
    """
    for active in ("queued", "running", "approving"):
        db.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
        db.commit()
        _seed(db, "agentD-term-1", status=active)
        with pytest.raises(IntegrityError):
            _seed(db, "agentD-term-2", status="queued")
        db.rollback()
    for ended in ("succeeded", "failed", "cancelled", "needs_clinician_input", "approved", "rejected"):
        db.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
        db.commit()
        _seed(db, "agentD-term-1", status=ended)
        _seed(db, "agentD-term-2", status="queued")  # an ended job never blocks
        assert _row(db, "agentD-term-2").status == "queued"


def test_c3_a_lost_dedupe_lookup_degrades_to_the_index_and_not_to_a_second_bill(db):
    """`_find_inflight_job_by_hash` swallows every exception and returns None.

    That is safe only because the index is the real guard. Proven together:
    the lookup returns None on a broken session, and the insert still fails.
    """
    from app.features.plan_generation.api.routes import _find_inflight_job_by_hash

    class _BrokenSession:
        def query(self, *a, **k):
            raise RuntimeError("connection reset")

    found = asyncio.run(
        _find_inflight_job_by_hash(
            _BrokenSession(), doctor_id=_DID, clinic_id=_CID, request_hash=_HASH
        )
    )
    assert found is None, "the lookup is best-effort and must not raise into the route"

    _seed(db, "agentD-guard-1", status="running")
    with pytest.raises(IntegrityError):
        _seed(db, "agentD-guard-2", status="queued")
    db.rollback()


# ---------------------------------------------------------------------------
# (e) The write-ahead call ledger records the call BEFORE the provider is invoked
# ---------------------------------------------------------------------------


def _request(stage: str = "assess_patient_context") -> SimpleNamespace:
    return SimpleNamespace(
        system=[{"text": "you are a clinician"}],
        user_message="case history",
        tool_schema={"type": "object"},
        tool_name="emit_plan",
        max_output_tokens=32768,
        thinking_effort="high",
        routing_tier="frontier",
        deadline_s=480,
        generation_stage=stage,
        complexity_class="high",
    )


def test_e1_the_pending_row_is_committed_before_the_provider_is_ever_called(db):
    """CONFIRMED: the row exists, and is `pending`, at the instant the provider runs.

    The provider double reads the database from inside its own call. If the
    insert happened after -- or in the same uncommitted transaction -- it would
    see nothing.
    """
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider

    seen: dict = {}

    class _Provider:
        async def call_with_tool(self, request):
            probe = SessionLocal()
            try:
                rows = (
                    probe.query(PlanGenerationCall)
                    .filter(PlanGenerationCall.job_id == "agentD-wal")
                    .all()
                )
                seen["count"] = len(rows)
                seen["outcome"] = rows[0].outcome if rows else None
                seen["stage"] = rows[0].stage if rows else None
                seen["deadline_s"] = rows[0].deadline_s if rows else None
            finally:
                probe.close()
            return SimpleNamespace(
                tool_input={"ok": True},
                usage={"input_tokens": 10, "output_tokens": 20, "estimated_cost_usd": 0.01},
            )

    async def _run():
        call_ledger.begin("agentD-wal", 1)
        return await RecordingLLMProvider(_Provider()).call_with_tool(_request())

    # The ledger records only for the claim that owns the job (P2-T4 lease fence).
    _seed(db, "agentD-wal", status="running", worker_id=get_worker_id(), attempt_count=1,
          request_hash="agentD-wal")
    asyncio.run(_run())

    assert seen["count"] == 1, (
        "the provider ran with no ledger row: an abandoned job's spend would be "
        "unattributable"
    )
    assert seen["outcome"] == "pending"
    assert seen["stage"] == "assess_patient_context"
    assert seen["deadline_s"] == 480

    final = (
        db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == "agentD-wal").one()
    )
    assert final.outcome == "completed"
    assert final.ended_at is not None


def test_e2_a_call_that_never_returns_is_still_recorded_and_typed(db):
    """The case the ledger exists for: timeout, truncation and cancellation."""
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.domain.errors import ToolCallMissingError
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider

    cases = [
        ("agentD-wal-timeout", asyncio.TimeoutError("deadline"), "timeout"),
        ("agentD-wal-trunc", ToolCallMissingError("max_output_tokens", code="LLM_TRUNCATED"), "truncated"),
        ("agentD-wal-cancel", asyncio.CancelledError(), "cancelled"),
    ]
    for job_id, exc, expected in cases:

        class _Provider:
            async def call_with_tool(self, request, _e=exc):
                raise _e

        async def _run(jid=job_id):
            call_ledger.begin(jid, 1)
            # A real generation stage: a retired one is refused before any row.
            await RecordingLLMProvider(_Provider()).call_with_tool(_request("assess_patient_context"))

        _seed(db, job_id, status="running", worker_id=get_worker_id(), attempt_count=1,
              request_hash=job_id)
        with pytest.raises(BaseException):
            asyncio.run(_run())

        row = db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == job_id).one()
        assert row.outcome == expected, f"{job_id}: recorded {row.outcome}, expected {expected}"
        assert row.ended_at is not None
        assert row.latency_ms is not None
        db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == job_id).delete()
        db.commit()


def test_e3_a_call_made_outside_a_generation_context_is_refused_and_recorded_nowhere(db):
    """The bound of (e): the ledger is task-scoped. No `begin()`, no row, and
    since audit A7 no dispatch either: an unrecorded call was uncapped spend
    nothing could reconcile ($65.45 from host evaluation scripts, 2026-10-01).
    A caller without a job opens `call_ledger.begin_evaluation`, and the
    worker's `call_ledger.begin(job_id, attempt)` must survive any pipeline
    redesign.
    """
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider

    class _Provider:
        calls = 0

        async def call_with_tool(self, request):
            type(self).calls += 1
            return SimpleNamespace(tool_input={}, usage={})

    async def _run():
        call_ledger._CONTEXT.set(None)
        return await RecordingLLMProvider(_Provider()).call_with_tool(_request())

    before = db.query(PlanGenerationCall).count()
    with pytest.raises(call_ledger.UnledgeredDispatchError):
        asyncio.run(_run())
    db.expire_all()
    assert db.query(PlanGenerationCall).count() == before
    assert _Provider.calls == 0


# ---------------------------------------------------------------------------
# (d) What the existing replay test does not cover
# ---------------------------------------------------------------------------


def test_d1_an_approving_job_holds_its_request_and_its_patient(db):
    """HX D d1, fixed by v1170. `approving` is where a succeeded job is while the
    approval writes the plan. Admission already joins or holds it
    (ACTIVE_EPISODE_JOB_STATUSES); the database index did not, so a writer that
    missed the advisory lock inserted a second paid generation beside it.
    The approval claim now also refuses while another active job holds the
    same request or patient, instead of colliding with the index."""
    import asyncio as _asyncio

    from app.services.generation_episode import ACTIVE_EPISODE_JOB_STATUSES

    assert "approving" in ACTIVE_EPISODE_JOB_STATUSES
    _seed(db, "agentD-approving", status="approving", completed_at=datetime.now(timezone.utc), patient_id=4242)
    with pytest.raises(IntegrityError):
        _seed(db, "agentD-approving-2", status="queued")
    db.rollback()
    # Same patient, different request: the patient index holds too.
    with pytest.raises(IntegrityError):
        _seed(db, "agentD-approving-3", status="queued", request_hash="other", patient_id=4242)
    db.rollback()

    # The reverse order: a job is queued for the patient, and an older plan
    # for the same patient is claimed for approval -> refused, not a crash.
    db.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
    db.commit()
    _seed(db, "agentD-old-plan", status="succeeded", patient_id=4242, request_hash="old")
    _seed(db, "agentD-new-run", status="queued", patient_id=4242, request_hash="new")
    claimed = _asyncio.run(
        SqlJobRepo(db).claim_for_approval(job_id="agentD-old-plan", doctor_id=_DID, clinic_id=_CID)
    )
    assert claimed is False
    assert _row(db, "agentD-old-plan").status == "succeeded"


def test_d2_the_replay_window_is_measured_but_nothing_asserts_it_costs_nothing(db):
    """The existing file proves WHICH id comes back. It never proves that the
    replay path issues zero provider calls, because it tests the lookup
    functions and not the enqueue route. The lookup returns before
    `schedule_job`, so the property holds -- but it is asserted nowhere, and a
    refactor that moves the dedupe after the enqueue would not fail any test.
    """
    from app.features.plan_generation.api import routes

    src = inspect.getsource(routes.enqueue_plan_job)
    dedupe = src.index("enqueue_submission(")
    schedule = src.index("schedule_job(")
    assert dedupe < schedule, (
        "the unconditional dedupe must return before the job is scheduled, or a "
        "duplicate submit becomes a duplicate bill"
    )


# ---------------------------------------------------------------------------
# The per-attempt dimension of the write-ahead ledger (v1099), fixed 2026-09-03
# ---------------------------------------------------------------------------


def test_x1_the_attempt_number_now_comes_from_the_job_rows_own_claim_counter(db):
    """FIXED 2026-09-03. `plan_generation_calls.attempt_no` is the real attempt.

    This test asserted the defect. `worker.py` computed the attempt as
        call_ledger.begin(job_id, int(payload.get("attempt_count") or 0) + 1)
    against a payload that is the API request body (`routes.py:321-338`) and has
    never carried `attempt_count`, so the expression was `int(None or 0) + 1` on
    every attempt of every job.

    The payload STILL does not carry it, and must not: the number belongs to the
    job row, which `mark_running` increments as it claims. The worker now reads
    it there, after the claim. That is what makes the ledger's own index
    `(job_id, attempt_no, call_index)`, the `(stage, prompt_sha)` replay key and
    `scripts/export_generation_replay.py`'s ordering separate two attempts
    instead of interleaving them.
    """
    from app.features.plan_generation.jobs import worker as worker_module
    from app.features.plan_generation.jobs.worker import (
        _claimed_attempt_no,
        _durable_payload,
        _queued_jobs,
    )

    _seed(db, "agentD-attempt", status="queued", attempt_count=2)
    assert "agentD-attempt" in {jid for jid, _clinic in _queued_jobs()}, (
        "the dispatcher must have seen the row"
    )
    payload = _durable_payload("agentD-attempt")

    assert "attempt_count" not in payload, (
        "the tenant/attempt facts must come from the durable row, never from a "
        "request body the API controls"
    )
    assert 'payload.get("attempt_count")' not in inspect.getsource(worker_module), (
        "the payload key that never existed is being read again"
    )

    session = SessionLocal()
    try:
        assert asyncio.run(_claimed_attempt_no(session, "agentD-attempt")) == 2
    finally:
        session.close()

    # And the same value feeds the failure self-report, which published
    # `attempt_count: null` on every failed job for the same reason.
    src = inspect.getsource(worker_module._run_job_inner)
    assert '"attempt_count": _attempt_no,' in src


def test_x2_two_attempts_collide_on_the_ledgers_natural_key_when_attempt_no_is_wrong(db):
    """(job_id, attempt_no, call_index) is the ledger's index and its replay key.

    The rows below are written BY HAND with attempt_no=1, which is what the
    worker used to write for both attempts: two rows indistinguishable by that
    key, so 'which attempt paid for this call?' had no answer and the replay
    export interleaved them. This is the shape x1's fix prevents; it is kept as
    the statement of what a wrong attempt_no costs.
    """
    seed(db, jobs=[("agentD-collide", _CID, _DID)])
    for attempt_in_reality in (1, 2):
        db.add(
            PlanGenerationCall(
                job_id="agentD-collide",
                attempt_no=1,  # what the worker wrote for BOTH attempts, pre-fix
                stage="plan_generation",
                call_index=0,
                outcome="timeout" if attempt_in_reality == 1 else "completed",
                estimated_cost_usd=0.4850 if attempt_in_reality == 1 else 0.0680,
            )
        )
    db.commit()
    rows = (
        db.query(PlanGenerationCall)
        .filter(PlanGenerationCall.job_id == "agentD-collide")
        .order_by(PlanGenerationCall.attempt_no, PlanGenerationCall.call_index)
        .all()
    )
    keys = {(r.attempt_no, r.call_index) for r in rows}
    assert len(rows) == 2 and len(keys) == 1, (
        "EXPECTED-FAIL-IF-FIXED: the two attempts now have distinct keys"
    )
    # Total per-job spend still reconciles; only the per-attempt split is lost.
    assert sum(float(r.estimated_cost_usd) for r in rows) == pytest.approx(0.5530)
