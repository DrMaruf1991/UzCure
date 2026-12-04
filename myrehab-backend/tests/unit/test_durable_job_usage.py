"""A killed worker's completed/pending physical rows survive in job summaries."""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application.durable_usage import reconcile_durable_usage


def call(attempt=1, stage="assess", cost=.02, outcome="completed"):
    return {"attempt_no": attempt, "stage": stage, "estimated_cost_usd": cost,
            "input_tokens": 10 if cost is not None else None,
            "output_tokens": 20 if cost is not None else None,
            "cached_tokens": 0, "reasoning_tokens": 0, "latency_ms": 100,
            "model": "fixture", "outcome": outcome}


def test_killed_earlier_attempt_is_reconciled_without_repeating_current():
    rows = [call(), call(stage="author"), call(2, "verify")]
    result = reconcile_durable_usage(rows, current={}, attempt_no=2)
    assert result["physical_calls"] == 3
    assert result["estimated_cost_usd"] == .06
    assert result["input_tokens"] == 30
    assert result["cost_is_partial"] is False
    again = reconcile_durable_usage(rows, current={}, attempt_no=2, prior_stages=result["by_stage"])
    assert again == result


def test_unknown_killed_dispatch_is_not_free_or_completed():
    result = reconcile_durable_usage([call(cost=None, outcome="pending")], current={}, attempt_no=2)
    assert result["physical_calls"] == 1
    assert result["calls"] == 0
    assert result["unknown_usage_calls"] == 1
    assert result["cost_is_partial"] is True
    assert result["estimated_cost_usd"] == 0  # explicitly partial known subtotal


def test_missing_recording_retains_memory_subtotal_without_double_count():
    memory = {"by_stage": {"assess": {"physical_calls": 2, "calls": 2, "input_tokens": 20,
                                      "output_tokens": 40, "estimated_cost_usd": .04}}}
    result = reconcile_durable_usage([call()], current=memory, attempt_no=1)
    assert result["physical_calls"] == 2
    assert result["estimated_cost_usd"] == .04
    assert result["cost_is_partial"] is True
    assert result["by_stage"]["assess"]["ledger_coverage_incomplete"]


def test_prior_unrecorded_usage_is_retained_as_floor_not_added_twice():
    prior = {"assess": {"physical_calls": 2, "calls": 2, "estimated_cost_usd": .08}}
    result = reconcile_durable_usage([call()], current={}, attempt_no=2, prior_stages=prior)
    assert result["estimated_cost_usd"] == .08
    assert result["physical_calls"] == 2
    assert result["cost_is_partial"] is True


def test_local_context_rejection_does_not_become_paid_physical_call():
    result = reconcile_durable_usage([call(cost=None, outcome="context_overflow")], current={}, attempt_no=1)
    assert result["physical_calls"] == 0
    assert result["cost_is_partial"] is False


def test_incomplete_legacy_stage_map_preserves_known_unattributed_residual():
    current = {"estimated_cost_usd": .06, "input_tokens": 30,
               "by_stage": {"author": {"estimated_cost_usd": .04, "input_tokens": 20}}}
    result = reconcile_durable_usage([], current=current, attempt_no=1)
    assert result["estimated_cost_usd"] == .06
    assert result["input_tokens"] == 30
    assert result["by_stage"]["unattributed"]["estimated_cost_usd"] == .02
    assert result["cost_is_partial"]


@pytest.fixture
def db(monkeypatch):
    import app.models  # noqa: F401
    from app.db.database import Base
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.llm_usage_log import LLMUsageLog
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[PlanGenerationJob.__table__, PlanGenerationCall.__table__, LLMUsageLog.__table__])
    monkeypatch.setattr("app.features.plan_generation.jobs.identity.get_worker_id", lambda: "owner2")
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


@pytest.mark.parametrize("outcome", ["completed", "pending"])
def test_actual_job_repo_rebuilds_usage_and_is_idempotent(db, outcome):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_job import PlanGenerationJob
    job = PlanGenerationJob(id="durable", doctor_id=1, clinic_id=1, request_hash="h",
                            request_payload={}, status="failed", worker_id="owner2", attempt_count=2)
    db.add(job)
    db.add(PlanGenerationCall(job_id=job.id, **call(cost=.02 if outcome == "completed" else None, outcome=outcome)))
    db.commit()
    repo = SqlJobRepo(db)
    asyncio.run(repo.record_usage(job_id=job.id, totals={}))
    db.refresh(job)
    first = job.stage_usage_json
    assert first["assess"]["physical_calls"] == 1
    assert first["assess"]["cost_is_partial"] is (outcome == "pending")
    if outcome == "pending":
        assert job.input_tokens is None and job.output_tokens is None
        assert job.estimated_cost_usd is None
    asyncio.run(repo.record_usage(job_id=job.id, totals={}))
    db.refresh(job)
    assert job.stage_usage_json == first


def test_displaced_owner_cannot_replace_summary(db):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.models.plan_generation_job import PlanGenerationJob
    job = PlanGenerationJob(id="fenced", doctor_id=1, clinic_id=1, request_hash="h2", request_payload={},
                            status="succeeded", worker_id="different-owner", estimated_cost_usd=.42)
    db.add(job)
    db.commit()
    asyncio.run(SqlJobRepo(db).record_usage(job_id=job.id, totals={}))
    db.refresh(job)
    assert float(job.estimated_cost_usd) == .42


@pytest.mark.parametrize("with_stages", [False, True])
def test_no_dispatch_terminal_write_preserves_legacy_known_spend_and_model(db, with_stages):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.models.plan_generation_job import PlanGenerationJob
    prior = {"author": {"estimated_cost_usd": .42, "input_tokens": 42, "output_tokens": 8,
                         "physical_calls": 1, "calls": 1, "cost_is_partial": False,
                         "unknown_usage_calls": 0}} if with_stages else None
    job = PlanGenerationJob(id="legacy-no-dispatch", doctor_id=1, clinic_id=1,
                            request_hash="legacy", request_payload={}, status="failed",
                            worker_id="owner2", attempt_count=2, estimated_cost_usd=.42,
                            input_tokens=42, output_tokens=8, model="legacy-known-model",
                            stage_usage_json=prior)
    db.add(job)
    db.commit()
    for _ in range(2):
        asyncio.run(SqlJobRepo(db).record_usage(job_id=job.id, totals={}))
        db.refresh(job)
        assert float(job.estimated_cost_usd) == .42
        assert job.input_tokens == 42 and job.output_tokens == 8
        assert job.model == "legacy-known-model"
        assert any(stage.get("cost_is_partial") for stage in job.stage_usage_json.values())
        assert any(stage.get("ledger_coverage_incomplete") for stage in job.stage_usage_json.values())
        if not with_stages:
            from app.features.plan_generation.application.usage_completeness import usage_completeness
            assert usage_completeness(job.stage_usage_json)["unknown_usage_calls"] is None
