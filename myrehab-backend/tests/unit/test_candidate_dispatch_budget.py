"""A lease boundary resumes completed stages without an ambiguous new charge."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import call_ledger, dispatch_budget, spend_ledger
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.dispatch_budget import CandidateJobBudgetBoundary
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.fallback_provider import _failure_disposition_for_request
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint, SequenceProvider, no_sleep, request, response


@pytest.mark.asyncio
async def test_completed_response_replays_before_fresh_budget_is_needed(monkeypatch):
    monkeypatch.setattr(dispatch_budget, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    store, inner = MemoryCheckpoint(), SequenceProvider(response(), response())
    first = CandidateRecoveryProvider(inner, store, sleep=no_sleep, job_deadline_monotonic=1150)
    await first.call_with_tool(request())
    later_stage = replace(request(), tool_name="author", generation_stage="author_grounded_rehabilitation_plan")
    blocked = CandidateRecoveryProvider(inner, store, sleep=no_sleep, job_deadline_monotonic=1010)
    replay = await blocked.call_with_tool(request())
    assert replay.replayed
    with pytest.raises(CandidateJobBudgetBoundary):
        await blocked.call_with_tool(later_stage)
    assert len(inner.requests) == 1
    assert all(entry["state"] == "complete" for entry in store.entries.values())
    resumed = CandidateRecoveryProvider(inner, store, sleep=no_sleep, job_deadline_monotonic=1600)
    assert (await resumed.call_with_tool(request())).replayed
    await resumed.call_with_tool(later_stage)
    assert len(inner.requests) == 2


@pytest.mark.asyncio
async def test_leaf_boundary_is_checked_before_any_pending_row_or_vendor_dispatch(monkeypatch):
    monkeypatch.setattr(dispatch_budget, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    call_ledger.begin("fixture", 1)
    spend_ledger.begin()
    inner = SequenceProvider(response())
    recorder = RecordingLLMProvider(inner)
    async def forbidden_insert(*args):
        raise AssertionError("A refused local dispatch must not insert a physical pending row")
    monkeypatch.setattr(recorder, "_insert_pending", forbidden_insert)
    try:
        with pytest.raises(CandidateJobBudgetBoundary):
            await recorder.call_with_tool(replace(request(), job_deadline_monotonic=1010))
        assert inner.requests == []
        assert spend_ledger.totals().get("physical_calls", 0) == 0
    finally:
        call_ledger._CONTEXT.set(None)


def test_boundary_never_falls_back_or_trips_a_provider_breaker():
    decision = _failure_disposition_for_request(CandidateJobBudgetBoundary("fixture"), request())
    assert not decision.failover and not decision.count_for_breaker


def test_rate_limit_cause_cannot_hide_the_subsequent_local_budget_handoff():
    from app.features.plan_generation.application.technical_failure import technical_failure_summary
    older = RuntimeError("fixture rate limit")
    older.status_code = 429
    boundary = CandidateJobBudgetBoundary("fixture handoff")
    boundary.__context__ = older
    assert technical_failure_summary(boundary)["code"] == "CANDIDATE_JOB_BUDGET_BOUNDARY"


def test_backoff_must_fit_alongside_the_complete_call_and_finalization(monkeypatch):
    monkeypatch.setattr(dispatch_budget, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    req = replace(request(), job_deadline_monotonic=1138)
    dispatch_budget.assert_dispatch_budget(req)
    with pytest.raises(CandidateJobBudgetBoundary):
        dispatch_budget.assert_dispatch_budget(req, additional_seconds=5)


@pytest.mark.asyncio
async def test_typed_recorder_timeout_retains_effective_ceiling_and_stops_repeat():
    # The recorder dispatches only inside a call ledger (audit A7). A caller
    # with no job opens an evaluation run, which needs no job row.
    import uuid

    from app.db.database import Base, SessionLocal, engine
    from app.models.llm_usage_log import LLMUsageLog
    from app.models.plan_generation_call import PlanGenerationCall

    Base.metadata.create_all(
        bind=engine, tables=[PlanGenerationCall.__table__, LLMUsageLog.__table__]
    )
    key = call_ledger.begin_evaluation("typed-timeout-" + uuid.uuid4().hex[:8], cap=6)
    failure = TimeoutError("fixture")
    failure.deadline_ceiling_reached = True
    failure.effective_deadline_s = 90
    inner = SequenceProvider(failure, response())
    from app.features.plan_generation.domain.errors import LLMTimeoutError
    with pytest.raises(LLMTimeoutError) as caught:
        await CandidateRecoveryProvider(RecordingLLMProvider(inner), sleep=no_sleep).call_with_tool(request())
    assert caught.value.deadline_ceiling_reached
    assert len(inner.requests) == 1
    # The one timed-out request is on the ledger as what it was.
    with SessionLocal() as db:
        outcomes = [
            row.outcome for row in db.query(PlanGenerationCall).filter_by(job_id=key).all()
        ]
    assert outcomes == ["timeout"]
