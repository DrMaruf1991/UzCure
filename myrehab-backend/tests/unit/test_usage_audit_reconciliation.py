"""Regression evidence for independent audit F4/F5/F8; no external API calls."""
from types import SimpleNamespace
import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.durable_usage import reconcile_durable_usage
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.domain.errors import ToolCallMissingError


def memory_entry(identity=31):
    return dict(physical_call_id=identity, generation_stage="author", model="gpt-5.6-terra",
                input_tokens=100, output_tokens=50, cache_read_tokens=20, reasoning_tokens=10,
                latency_ms=300, estimated_cost_usd=.000784)


def summary(entries):
    return {"call_entries": entries, "by_stage": spend_ledger._aggregate_by_stage(entries)}


def pending(identity=31):
    return dict(id=identity, attempt_no=1, stage="author", outcome="pending", model=None,
                input_tokens=None, output_tokens=None, cached_tokens=None, reasoning_tokens=None,
                latency_ms=None, estimated_cost_usd=None)


def test_known_current_call_replaces_its_pending_accounting_by_identity():
    result = reconcile_durable_usage([pending()], current=summary([memory_entry()]), attempt_no=1)
    assert (result["physical_calls"], result["calls"], result["aborted_calls"], result["unknown_usage_calls"]) == (1, 1, 0, 0)
    assert result["cost_is_partial"] is False
    assert result["estimated_cost_usd"] == .000784


def test_different_physical_ids_are_not_mistaken_for_one_call_in_same_stage():
    result = reconcile_durable_usage([pending()], current=summary([memory_entry(32)]), attempt_no=1)
    assert result["physical_calls"] == 2
    assert result["calls"] == 1 and result["aborted_calls"] == 0
    assert result["by_stage"]["author"]["pending_calls"] == 1
    assert result["unknown_usage_calls"] == 1 and result["cost_is_partial"]


@pytest.fixture
def db(monkeypatch):
    import app.models  # noqa: F401
    from app.db.database import Base
    from app.models.llm_usage_log import LLMUsageLog
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_generation_call import PlanGenerationCall
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[PlanGenerationJob.__table__, PlanGenerationCall.__table__, LLMUsageLog.__table__])
    monkeypatch.setattr("app.features.plan_generation.jobs.identity.get_worker_id", lambda: "audit-worker")
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def test_a_completed_call_remains_successful_when_later_generation_fails(db):
    from app.features.plan_generation.jobs.worker import _record_generation_usage
    from app.models.llm_usage_log import LLMUsageLog
    _record_generation_usage(db, 1, 42, 1, summary([memory_entry(None)]), success=False)
    row = db.query(LLMUsageLog).one()
    assert row.outcome == "completed" and row.success is True


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", ["not json", "[]", "null"])
async def test_malformed_vendor_output_preserves_billed_usage_at_recorder(raw, monkeypatch):
    from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    response = SimpleNamespace(model="gpt-5.6-terra", status="completed", incomplete_details=None, output_text=raw,
        usage=SimpleNamespace(input_tokens=100, output_tokens=50,
            input_tokens_details=SimpleNamespace(cached_tokens=20),
            output_tokens_details=SimpleNamespace(reasoning_tokens=10)))
    async def create(**kwargs):
        from tests.features.plan_generation.infrastructure.openai_stream_fakes import respond

        return respond(kwargs, response)
    provider = RecordingLLMProvider(OpenAILLMProvider(client=SimpleNamespace(responses=SimpleNamespace(create=create)), model="gpt-5.6-terra", api_key="local-fixture"))
    finalized = []
    async def insert(*args, **kwargs):
        return 31
    async def finalize(row_id, outcome, usage, *args, **kwargs):
        finalized.append((row_id, outcome, usage))
    monkeypatch.setattr(provider, "_insert_pending", insert)
    monkeypatch.setattr(provider, "_finalise", finalize)
    # This test replaces the durable recorder with an in-memory receipt.
    # Exercise the budget/real-row contract separately in test_generation_wire_spend_budget.
    async def reserve(**kwargs):
        assert kwargs['input_tokens'] > 0 and kwargs['output_tokens'] > 0
    monkeypatch.setattr('app.features.plan_generation.infrastructure.wire_spend_budget.reserve_wire_budget', reserve)
    token = call_ledger._CONTEXT.set(None)
    call_ledger.begin("usage-fixture", 1)
    spend_ledger.begin()
    try:
        with pytest.raises(ToolCallMissingError):
            await provider.call_with_tool(LLMRequest(system=[], user_message="Synthetic adapter contract fixture.",
                tool_schema={"type":"object", "properties":{"ok":{"type":"boolean"}}, "required":["ok"]},
                tool_name="submit_plan", max_output_tokens=1024, generation_stage="author"))
        usage = finalized[0][2]
        assert usage["input_tokens"] == 100 and usage["output_tokens"] == 50
        assert usage["cached_tokens"] == 20 and usage["reasoning_tokens"] == 10
        assert usage["estimated_cost_usd"] == pytest.approx(.000764)
        assert spend_ledger.totals()["unknown_usage_calls"] == 0
    finally:
        call_ledger._CONTEXT.reset(token)


def test_canonical_completed_usage_survives_lost_call_finalization_and_empty_replay(db):
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.features.plan_generation.jobs.worker import _record_generation_usage
    job = PlanGenerationJob(id="canonical-gap", doctor_id=1, patient_id=42, clinic_id=1, request_hash="gap",
                            request_payload={}, status="failed", worker_id="audit-worker", attempt_count=1)
    db.add(job)
    db.add(PlanGenerationCall(job_id=job.id, **pending()))
    db.commit()
    token = call_ledger._CONTEXT.set(None)
    call_ledger.begin(job.id, 1)
    try:
        current = summary([memory_entry()])
        _record_generation_usage(db, 1, 42, 1, current, success=False)
        for totals in (current, {}):
            asyncio.run(SqlJobRepo(db).record_usage(job_id=job.id, totals=totals))
            db.refresh(job)
            stage = job.stage_usage_json["author"]
            assert (stage["physical_calls"], stage["calls"], stage.get("aborted_calls", 0), stage["unknown_usage_calls"]) == (1, 1, 0, 0)
            assert stage["cost_is_partial"] is False
            assert job.input_tokens == 100 and job.output_tokens == 50
        db.expire_all()
        assert db.query(PlanGenerationCall).one().outcome == "pending", "accounting cannot fabricate a recoverable clinical response"
    finally:
        call_ledger._CONTEXT.reset(token)


def test_legacy_known_cost_does_not_turn_unknown_token_totals_into_zero(db):
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    job = PlanGenerationJob(id="legacy-unknown-tokens", doctor_id=1, patient_id=42, clinic_id=1,
                            request_hash="legacy-unknown-tokens", request_payload={}, status="failed",
                            worker_id="audit-worker", attempt_count=1, estimated_cost_usd=.42,
                            input_tokens=None, output_tokens=None, cache_read_tokens=None)
    db.add(job)
    db.commit()
    for _ in range(2):
        asyncio.run(SqlJobRepo(db).record_usage(job_id=job.id, totals={}))
        db.refresh(job)
        assert float(job.estimated_cost_usd) == .42
        assert job.input_tokens is None and job.output_tokens is None
        assert job.cache_read_tokens is None


def test_exact_canonical_backfill_clears_pending_partial_counts_and_flags(db):
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.features.plan_generation.jobs.worker import _record_generation_usage
    job = PlanGenerationJob(id="pending-then-known", doctor_id=1, patient_id=42, clinic_id=1,
                            request_hash="pending-then-known", request_payload={}, status="failed",
                            worker_id="audit-worker", attempt_count=1)
    db.add(job)
    db.add(PlanGenerationCall(job_id=job.id, **pending()))
    db.commit()
    asyncio.run(SqlJobRepo(db).record_usage(job_id=job.id, totals={}))
    db.refresh(job)
    assert job.stage_usage_json["author"]["cost_is_partial"] is True
    token = call_ledger._CONTEXT.set(None)
    call_ledger.begin(job.id, 1)
    try:
        _record_generation_usage(db, 1, 42, 1, summary([memory_entry()]), success=False)
        for _ in range(2):
            asyncio.run(SqlJobRepo(db).record_usage(job_id=job.id, totals={}))
            db.refresh(job)
            stage = job.stage_usage_json["author"]
            assert stage["physical_calls"] == stage["calls"] == 1
            assert stage["unknown_usage_calls"] == stage["aborted_calls"] == 0
            assert stage["cost_is_partial"] is False
            assert not stage.get("ledger_coverage_incomplete")
            assert float(job.estimated_cost_usd) == .0008
        assert db.query(PlanGenerationCall).one().outcome == "pending"
    finally:
        call_ledger._CONTEXT.reset(token)
