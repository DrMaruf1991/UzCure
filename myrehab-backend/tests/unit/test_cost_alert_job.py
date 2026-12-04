"""P3 #16: cost-alert job aggregates 24h spend and logs warning.

Run on real rows in a private database. These tests used to stub the query
chain with a MagicMock shaped like the one llm_usage_logs query the job made;
since audit A7 the job also reads the physical call ledger (every recorded
plan-generation request), which is covered with evaluations and jobs side by
side in test_no_paid_dispatch_without_a_ledger.py.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.llm_usage_log import LLMUsageLog
from app.models.plan_generation_call import PlanGenerationCall
from app.services.cost_alert_job import _aggregate_24h_cost
from app.services.monitoring import log_llm_usage
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine, [PlanGenerationCall.__table__, LLMUsageLog.__table__]
    )
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _usage(db, provider, cost):
    """An LLM call outside plan generation: a usage row with no ledger row."""
    log_llm_usage(
        db,
        provider=provider,
        model="m",
        input_tokens=10,
        output_tokens=10,
        latency_ms=5,
        estimated_cost_usd=cost,
        endpoint="subtask",
    )


def test_aggregate_returns_zero_for_empty(db):
    out = _aggregate_24h_cost(db)
    assert out["total_usd"] == 0.0
    assert out["total_calls"] == 0
    assert out["unknown_cost_calls"] == 0
    assert out["by_provider"] == {}
    assert {source: data["calls"] for source, data in out["by_source"].items()} == {
        "plan_generation_jobs": 0,
        "evaluations": 0,
        "other_llm_usage": 0,
        "retrieval_embeddings": 0,
    }


def test_aggregate_sums_provider_costs(db):
    _usage(db, "claude", 10.0)
    _usage(db, "claude", 2.5)
    _usage(db, "openai", 3.25)
    out = _aggregate_24h_cost(db)
    assert out["total_usd"] == 15.75
    assert out["total_calls"] == 3
    assert out["by_provider"]["claude"]["cost_usd"] == 12.5
    assert out["by_provider"]["claude"]["calls"] == 2
    assert out["by_provider"]["openai"] == {"cost_usd": 3.25, "calls": 1}


def test_aggregate_handles_null_cost(db):
    _usage(db, "claude", None)
    out = _aggregate_24h_cost(db)
    assert out["total_usd"] == 0.0
    assert out["total_calls"] == 1
    # A call with no reported cost is counted and said to be unpriced.
    assert out["unknown_cost_calls"] == 1


# test_alert_skipped_when_under_budget, test_alert_skipped_when_no_telegram_config,
# test_alert_sent_when_over_budget_with_config removed — _send_telegram and
# TELEGRAM_BOT_TOKEN/TELEGRAM_COST_ALERT_CHAT_ID were intentionally removed from
# cost_alert_job.py; over-budget events are now surfaced via structured logging only.
