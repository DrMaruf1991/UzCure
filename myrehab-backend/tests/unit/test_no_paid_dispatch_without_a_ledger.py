"""A7: no paid provider request leaves the process without a durable row and a cap.

THE DEFECT (forensic audit A, finding A7, 2026-10-01). Host-side evaluation
scripts built the production chain (`build_llm_provider()`) and called it with
no call-ledger context open. The recording leaf wrote a row only when a context
was bound (`call_recorder.py`, `if ctx is not None`), the six-call cap read that
same context (`dispatch_budget.py`) and the spend ledger ignored calls with no
ledger open; only the worker ever opened one. 384 provider calls costing $65.45
left no row anywhere and met no cap, and the daily cost alert, which read only
`llm_usage_logs`, saw $34 of about $99. The accounting failed open.

THE CONTRACT THIS FILE HOLDS
* No ledger, no dispatch. The recording leaf refuses a request with no ledger
  open, with a typed error, before the network, through every wrapper the
  production chain puts around it, without failing over to a backup and
  without counting against a breaker. Only the offline fixture provider
  (`LLM_FIXTURE_MODE`, no vendor, cost 0) still runs with none.
* An evaluation spends through `call_ledger.begin_evaluation(run_id, cap=...)`:
  every request is reserved as a durable row before it is sent, counted
  against the run's cap exactly as a job's are (a reopened context does not
  reset it), settled with its usage and replayed into `llm_usage_logs`, with
  no fake job row anywhere.
* The daily cost alert counts every recorded paid call once: plan-generation
  requests from their write-ahead ledger (job and evaluation alike), every
  other LLM call from `llm_usage_logs`.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.dispatch_budget import PhysicalCallCapReached
from app.features.plan_generation.application.ports import LLMRequest, LLMResponse
from app.features.plan_generation.application.spend_ledger import SpendTrackingLLMProvider
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.models.llm_usage_log import LLMUsageLog
from app.models.plan_generation_call import PlanGenerationCall

ASSESS = "assess_patient_context"
AUTHOR = "author_grounded_rehabilitation_plan"
VERIFY = "verify_complete_artifact"
REPAIR = "repair_rejected_artifact_paths"


# ── Doubles and helpers ─────────────────────────────────────────────────────


class _PaidLeaf:
    """Stands in for a vendor adapter: every request it receives is billed."""

    def __init__(self, cost: float = 0.25) -> None:
        self.requests = 0
        self.cost = cost

    async def call_with_tool(self, request: Any) -> LLMResponse:
        self.requests += 1
        return LLMResponse(
            tool_input={"ok": True},
            raw_text="{}",
            input_tokens=1000,
            output_tokens=200,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            latency_ms=40,
            model="gpt-5.6-terra",
            estimated_cost_usd=self.cost,
            provider="openai",
        )


def _request(stage: str = ASSESS) -> LLMRequest:
    return LLMRequest(
        system=[{"type": "text", "text": "SYS"}],
        user_message="an evaluation case",
        tool_schema={"type": "object"},
        tool_name="t",
        generation_stage=stage,
    )


def _recorded_leaf(leaf: Any) -> RecordingLLMProvider:
    """The leaf boundary exactly as `llm_factory._accounted_leaf` builds it."""
    return RecordingLLMProvider(SpendTrackingLLMProvider(leaf), provider_name="openai")


def _dispatch_error(provider: Any, request: LLMRequest) -> BaseException | None:
    """What one dispatch raised, or None when it returned."""
    try:
        asyncio.run(provider.call_with_tool(request))
    except Exception as exc:  # noqa: BLE001 - the test inspects it
        return exc
    return None


@pytest.fixture(autouse=True)
def _no_ledger_leaks():
    """Each test starts with no ledger open and leaves none behind."""
    calls = spend_ledger._CALLS.set(None)
    context = call_ledger._CONTEXT.set(None)
    yield
    call_ledger._CONTEXT.reset(context)
    spend_ledger._CALLS.reset(calls)


@pytest.fixture
def ledger_db(monkeypatch):
    """A private database holding only the two spend tables.

    The recorder, the usage replay and the alert open `SessionLocal` at call
    time, so this one binding isolates every write and read here from rows
    other tests leave in the shared file. `plan_generation_jobs` does not exist
    in it: an evaluation run must never need a job row.
    """
    from app.db import database

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    database.Base.metadata.create_all(
        bind=engine, tables=[PlanGenerationCall.__table__, LLMUsageLog.__table__]
    )
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    yield factory
    engine.dispose()


def _rows(factory, job_id: str | None = None) -> list[PlanGenerationCall]:
    with factory() as db:
        query = db.query(PlanGenerationCall)
        if job_id is not None:
            query = query.filter(PlanGenerationCall.job_id == job_id)
        return query.order_by(PlanGenerationCall.call_index).all()


def _usage(factory) -> list[LLMUsageLog]:
    with factory() as db:
        return db.query(LLMUsageLog).order_by(LLMUsageLog.id).all()


@pytest.fixture
def production_chain(monkeypatch):
    """`build_llm_provider()` over configured rows whose adapters are paid doubles."""
    from app.features.plan_generation.infrastructure import llm_factory
    from app.features.plan_generation.infrastructure import rate_limit_retry_provider as retry

    monkeypatch.setattr(llm_factory, "_cache", {})
    monkeypatch.setattr(llm_factory, "_row_preflight", {})
    # Both rows admitted, so the second one is a real failover leg.
    monkeypatch.setattr(llm_factory, "_TIER_AWARE_PROVIDERS", frozenset({"openai", "anthropic"}))
    monkeypatch.setattr(retry, "_BACKOFF_SECONDS", (0.0,))
    breakers: dict[str, Any] = {}

    class _Breaker:
        is_open = False

        def __init__(self, name: str) -> None:
            self.failures = 0

        def record_success(self) -> None:
            pass

        def record_failure(self) -> None:
            self.failures += 1

        def get_status(self) -> dict:
            return {"state": "closed", "failures": self.failures}

    monkeypatch.setattr(
        llm_factory, "_breaker_for", lambda name: breakers.setdefault(name, _Breaker(name))
    )

    class _Rows:
        def __init__(self, rows):
            self.rows = rows

        def query(self, *a):
            return self

        def filter(self, *a):
            return self

        def order_by(self, *a):
            return self

        def all(self):
            return self.rows

        def close(self):
            pass

    def build(*names: str):
        leaves = {name: _PaidLeaf() for name in names}
        rows = [
            SimpleNamespace(
                name=name,
                api_key_encrypted="stub-key",
                default_model="stub-model",
                is_enabled=True,
                priority=priority,
            )
            for priority, name in enumerate(names)
        ]
        monkeypatch.setattr(llm_factory, "SessionLocal", lambda: _Rows(rows))
        monkeypatch.setattr(
            llm_factory,
            "_PROVIDER_BUILDERS",
            {name: (lambda key, model, leaf=leaf: leaf) for name, leaf in leaves.items()},
        )
        return llm_factory.build_llm_provider(), leaves, breakers

    return build


# ── No ledger, no dispatch ──────────────────────────────────────────────────


def test_a_dispatch_with_no_ledger_open_is_refused_before_the_network(ledger_db):
    """THE REGRESSION. On the defective tree the request reached the vendor."""
    leaf = _PaidLeaf()

    error = _dispatch_error(_recorded_leaf(leaf), _request())

    assert leaf.requests == 0, "a paid request left the process with no ledger open"
    assert isinstance(error, call_ledger.UnledgeredDispatchError), error
    assert error.code == "UNLEDGERED_DISPATCH"
    # Refused before the reservation, so not even a pending row exists.
    assert _rows(ledger_db) == []
    assert _usage(ledger_db) == []


@pytest.mark.parametrize(
    "legs", [("openai",), ("openai", "anthropic")], ids=["single_leg", "failover_chain"]
)
def test_the_production_chain_refuses_it_on_every_leg_without_failing_over(
    ledger_db, production_chain, legs
):
    """Through the real retry, recording and fallback wrappers `build_llm_provider()`
    returns. The refusal is local: it is not retried, it does not move the request
    to the backup, and it is not a provider failure any breaker may count."""
    provider, leaves, breakers = production_chain(*legs)

    error = _dispatch_error(provider, _request())

    assert {name: leaf.requests for name, leaf in leaves.items()} == {name: 0 for name in legs}
    assert isinstance(error, call_ledger.UnledgeredDispatchError), error
    assert [breaker.failures for breaker in breakers.values()] == [0] * len(breakers)
    assert _rows(ledger_db) == []


def test_the_refusal_stays_local_whatever_its_text_says():
    """Its disposition is decided by its code, as the cap refusal's is. The
    provider classifier's last resort reads exception text for transient words,
    and the refusal's text carries the request's stage name: decided by text, a
    refusal that reads "timeout" would fail over to the backup and count
    against the breaker of a provider that was never called."""
    from app.features.plan_generation.infrastructure.fallback_provider import (
        _failure_disposition_for_request,
    )

    refusal = call_ledger.UnledgeredDispatchError(
        "recheck_after_timeout: no call ledger is open; no request was dispatched"
    )
    disposition = _failure_disposition_for_request(refusal, _request())
    assert (disposition.failover, disposition.count_for_breaker) == (False, False)


def test_the_refusal_is_typed_like_the_seventh_dispatch_refusal():
    """Not a physical call; never retried by the recovery layer; classified as
    itself, never as a malformed answer, also when it wraps an older cause."""
    from app.features.plan_generation.application.candidate_recovery import _recoverable
    from app.features.plan_generation.application.technical_failure import (
        technical_failure_summary,
    )
    from app.features.plan_generation.domain.errors import LLMUpstreamError

    refusal = call_ledger.UnledgeredDispatchError("fixture refusal")
    assert isinstance(refusal, LLMUpstreamError)
    assert refusal.physical_call is False
    assert _recoverable(refusal) is False
    assert technical_failure_summary(refusal)["code"] == "UNLEDGERED_DISPATCH"
    wrapped = LLMUpstreamError("outer")
    wrapped.__cause__ = refusal
    assert technical_failure_summary(wrapped)["code"] == "UNLEDGERED_DISPATCH"


def _pipeline(llm: Any):
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_recovery import (
        CandidateRecoveryProvider,
    )
    from app.features.plan_generation.infrastructure.fixture_provider import (
        FixtureEvidenceRetriever,
    )
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchExerciseRepo, bench_pool

    async def no_sleep(_):
        pass

    return CandidatePipeline(
        llm=CandidateRecoveryProvider(llm, sleep=no_sleep),
        evidence_retriever=FixtureEvidenceRetriever(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


_CASE = "Adult after knee surgery. Walking with a frame and clinically stable."


def test_an_unledgered_pipeline_run_stops_before_the_network_as_a_local_fault(ledger_db):
    """What a harness that forgets the ledger now sees: the three-call pipeline
    stops at its first call, nothing is sent, and the run states the cause. Not
    INVALID_JSON, the default for an unknown cause: no answer exists to be
    malformed, and another paid attempt cannot repair a missing ledger."""
    leaf = _PaidLeaf()

    outcome = asyncio.run(
        _pipeline(_recorded_leaf(leaf)).run(
            case_text=_CASE, target_language="en", source_ids=["case_history"]
        )
    )

    assert leaf.requests == 0
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "local_runtime_failure"
    assert outcome.technical_failure["code"] == "UNLEDGERED_DISPATCH"
    assert _rows(ledger_db) == []


def test_fixture_mode_still_runs_the_three_calls_offline_with_no_ledger_open(
    ledger_db, monkeypatch
):
    """The one exemption: the local fixture never opens a socket and bills 0.0.
    The full three-call pipeline runs over the chain `build_llm_provider()`
    returns in fixture mode, with no ledger open and nothing to record."""
    from app.core import config
    from app.features.plan_generation.infrastructure import llm_factory
    from app.features.plan_generation.infrastructure.fixture_provider import FixtureLLMProvider

    monkeypatch.setattr(config.settings, "LLM_FIXTURE_MODE", True)
    monkeypatch.setattr(llm_factory, "_cache", {})
    provider = llm_factory.build_llm_provider()
    fixture = provider
    while not isinstance(fixture, FixtureLLMProvider):
        fixture = fixture._inner

    outcome = asyncio.run(
        _pipeline(provider).run(case_text=_CASE, target_language="en", source_ids=["case_history"])
    )

    assert outcome.disposition == "PROCEED", outcome.findings[-3:]
    assert [call["stage"] for call in fixture.calls] == [ASSESS, AUTHOR, VERIFY]
    assert _rows(ledger_db) == []


# ── An evaluation run spends through its own ledger ─────────────────────────


def test_an_evaluation_run_is_recorded_and_capped_like_a_job(ledger_db, monkeypatch):
    from app.features.plan_generation.infrastructure import job_repo

    def _no_job_to_fence(*args, **kwargs):
        raise AssertionError("an evaluation run has no job; it must never need a job row")

    monkeypatch.setattr(job_repo, "claim_is_current", _no_job_to_fence)
    leaf = _PaidLeaf(cost=0.25)
    provider = _recorded_leaf(leaf)

    key = call_ledger.begin_evaluation("october-candidate-01", cap=3)
    for stage in (ASSESS, AUTHOR, VERIFY):
        asyncio.run(provider.call_with_tool(_request(stage)))
    error = _dispatch_error(provider, _request(REPAIR))

    assert key == "eval:october-candidate-01"
    assert isinstance(error, PhysicalCallCapReached), error
    assert leaf.requests == 3, "a request past the run's cap reached the vendor"
    rows = _rows(ledger_db, key)
    assert [(r.call_index, r.attempt_no, r.stage, r.outcome) for r in rows] == [
        (0, 1, ASSESS, "completed"),
        (1, 1, AUTHOR, "completed"),
        (2, 1, VERIFY, "completed"),
    ]
    assert [(r.provider, r.model, float(r.estimated_cost_usd)) for r in rows] == [
        ("openai", "gpt-5.6-terra", 0.25)
    ] * 3
    assert all(r.reservation_token and r.prompt_sha and r.call_reason for r in rows)
    # Usage accounting sees each call once, attributable to the run.
    assert [
        (u.physical_call_id, u.job_id, u.endpoint, u.stage, u.outcome, u.success)
        for u in _usage(ledger_db)
    ] == [(r.id, key, "evaluation", r.stage, "completed", True) for r in rows]
    assert [float(u.estimated_cost_usd) for u in _usage(ledger_db)] == [0.25] * 3
    # And the run's own in-memory totals are its own.
    totals = spend_ledger.totals()
    assert totals["physical_calls"] == 3
    assert totals["estimated_cost_usd"] == pytest.approx(0.75)


def test_reopening_an_evaluation_run_does_not_reset_its_spent_budget(ledger_db):
    leaf = _PaidLeaf()
    provider = _recorded_leaf(leaf)

    call_ledger.begin_evaluation("reopened-run", cap=2)
    asyncio.run(provider.call_with_tool(_request()))
    asyncio.run(provider.call_with_tool(_request(AUTHOR)))
    call_ledger.begin_evaluation("reopened-run", cap=2)  # a fresh in-memory context
    error = _dispatch_error(provider, _request(VERIFY))

    assert isinstance(error, PhysicalCallCapReached), error
    assert leaf.requests == 2
    assert len(_rows(ledger_db, "eval:reopened-run")) == 2


@pytest.mark.parametrize(
    "run_id, cap",
    [
        ("run-ok", 0),
        ("run-ok", 7),
        ("run-ok", None),
        ("run-ok", True),
        ("run-ok", 2.0),
        ("", 3),
        ("has space", 3),
        ("eval:nested", 3),
        ("r" * 32, 3),
        (None, 3),
    ],
)
def test_an_evaluation_cannot_open_an_uncapped_or_unattributable_ledger(run_id, cap):
    """The cap is a job's (1..6). The run id must fit the ledger's job_id column
    with its prefix and carry nothing that could not be read back as the run."""
    with pytest.raises(ValueError):
        call_ledger.begin_evaluation(run_id, cap=cap)
    assert call_ledger.current() is None


def test_the_longest_run_id_fits_both_spend_tables():
    key = call_ledger.begin_evaluation("r" * 31, cap=1)
    assert len(key) <= PlanGenerationCall.__table__.c.job_id.type.length
    assert len(key) <= LLMUsageLog.__table__.c.job_id.type.length


# ── The daily cost alert sees every recorded paid call ──────────────────────


def _ledger_row(
    factory,
    job_id: str,
    index: int,
    *,
    cost: float | None,
    outcome: str = "completed",
    started_at: datetime | None = None,
) -> PlanGenerationCall:
    with factory() as db:
        row = PlanGenerationCall(
            reservation_token=uuid.uuid4().hex,
            job_id=job_id,
            attempt_no=1,
            stage=AUTHOR,
            call_index=index,
            provider=None if outcome == "pending" else "openai",
            model="gpt-5.6-terra",
            outcome=outcome,
            estimated_cost_usd=cost,
            **({"started_at": started_at} if started_at is not None else {}),
        )
        db.add(row)
        db.commit()
        return row


def _job_spend_as_the_worker_leaves_it(factory) -> None:
    """A claimed job's two calls: ledger rows plus their canonical usage rows."""
    from app.services.monitoring import log_llm_usage

    job = uuid.uuid4().hex
    for index, cost in enumerate((0.40, 0.10)):
        row = _ledger_row(factory, job, index, cost=cost)
        with factory() as db:
            log_llm_usage(
                db,
                provider="openai",
                model="gpt-5.6-terra",
                input_tokens=1000,
                output_tokens=200,
                latency_ms=40,
                estimated_cost_usd=cost,
                job_id=job,
                attempt_no=1,
                stage=AUTHOR,
                outcome="completed",
                endpoint="plan_v2",
                physical_call_id=row.id,
            )


def _other_subsystem_spend(factory, cost: float = 0.05) -> None:
    """A call outside plan generation, which has no physical ledger row."""
    from app.services.monitoring import log_llm_usage

    with factory() as db:
        log_llm_usage(
            db,
            provider="openai",
            model="gpt-5.4",
            input_tokens=10,
            output_tokens=10,
            latency_ms=5,
            estimated_cost_usd=cost,
            endpoint="subtask",
        )


def test_the_cost_alert_counts_job_and_evaluation_spend_once_each(ledger_db):
    from app.services.cost_alert_job import _aggregate_24h_cost

    _job_spend_as_the_worker_leaves_it(ledger_db)
    _other_subsystem_spend(ledger_db)
    provider = _recorded_leaf(_PaidLeaf(cost=0.25))
    call_ledger.begin_evaluation("alert-run", cap=6)
    asyncio.run(provider.call_with_tool(_request()))
    asyncio.run(provider.call_with_tool(_request(AUTHOR)))

    with ledger_db() as db:
        summary = _aggregate_24h_cost(db)

    assert summary["total_usd"] == pytest.approx(0.40 + 0.10 + 0.25 + 0.25 + 0.05)
    assert summary["total_calls"] == 5
    assert summary["unknown_cost_calls"] == 0
    assert summary["by_source"] == {
        "plan_generation_jobs": {"cost_usd": 0.5, "calls": 2},
        "evaluations": {"cost_usd": 0.5, "calls": 2},
        "other_llm_usage": {"cost_usd": 0.05, "calls": 1},
    }
    assert summary["by_provider"] == {"openai": {"cost_usd": 1.05, "calls": 5}}


def test_a_recorded_paid_call_without_its_usage_row_is_still_in_the_alert(ledger_db):
    """A worker that died after the vendor answered settled the ledger row and
    never wrote the canonical usage row. The spend happened and is recorded; the
    alert must not depend on a best-effort copy of it. A call still pending has
    an unknown bill: counted as a call, stated as unknown, never priced as zero
    without saying so."""
    from app.services.cost_alert_job import _aggregate_24h_cost

    job = uuid.uuid4().hex
    _ledger_row(ledger_db, job, 0, cost=0.40)
    _ledger_row(ledger_db, job, 1, cost=None, outcome="pending")
    # Not spend: older than the window, and a request that was never sent.
    _ledger_row(
        ledger_db,
        job,
        2,
        cost=9.0,
        started_at=datetime.now(timezone.utc) - timedelta(hours=25),
    )
    _ledger_row(ledger_db, job, 3, cost=None, outcome="context_overflow")

    with ledger_db() as db:
        summary = _aggregate_24h_cost(db)

    assert summary["total_usd"] == pytest.approx(0.40)
    assert summary["total_calls"] == 2
    assert summary["unknown_cost_calls"] == 1


def test_an_over_budget_alert_names_the_evaluation_spend(ledger_db, monkeypatch, caplog):
    from app.core import config
    from app.services import cost_alert_job

    monkeypatch.setattr(cost_alert_job, "SessionLocal", ledger_db)
    monkeypatch.setattr(config.settings, "DAILY_COST_BUDGET_USD", 0.10, raising=False)
    provider = _recorded_leaf(_PaidLeaf(cost=0.25))
    call_ledger.begin_evaluation("over-budget-run", cap=6)
    asyncio.run(provider.call_with_tool(_request()))
    asyncio.run(provider.call_with_tool(_request(AUTHOR)))

    with caplog.at_level(logging.INFO):
        asyncio.run(cost_alert_job.daily_cost_alert_job())

    warnings = [
        r.getMessage()
        for r in caplog.records
        if r.levelno == logging.WARNING and "OVER BUDGET" in r.getMessage()
    ]
    assert warnings, "spend of $0.50 against a $0.10 budget raised no alert"
    assert "24h spend $0.50" in warnings[0]
    assert "evaluations: $0.5000 (2 calls)" in warnings[0]
