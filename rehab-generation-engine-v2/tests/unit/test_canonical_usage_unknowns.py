"""Persist physical failures without replacing unreported provider usage with zero."""

from dataclasses import replace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.features.plan_generation.application import spend_ledger
from app.features.plan_generation.application.ports import LLMResponse
from app.features.plan_generation.jobs.worker import (
    _record_failed_usage,
    _record_generation_usage,
)
from app.models.llm_usage_log import LLMUsageLog
from app.services.monitoring import get_cost_summary
from tests.fixture_schema import create_tables


@pytest.fixture
def ledger_db():
    engine = create_engine("sqlite://")
    create_tables(engine, LLMUsageLog)
    token = spend_ledger._CALLS.set([])
    try:
        with Session(engine) as db:
            yield db
    finally:
        spend_ledger._CALLS.reset(token)
        engine.dispose()


def completed_response():
    return LLMResponse(
        tool_input={"ok": True},
        raw_text="",
        input_tokens=100,
        output_tokens=20,
        cache_read_tokens=0,
        cache_creation_tokens=0,
        latency_ms=10,
        estimated_cost_usd=0.02,
        model="claude-stub",
    )


def test_all_failed_dispatch_is_logged_with_sql_null_usage(ledger_db):
    spend_ledger.record_aborted(stage="verify_complete_artifact", outcome="timeout")
    _record_failed_usage(ledger_db, 1, 2, 3, spend_ledger.totals())
    row = ledger_db.query(LLMUsageLog).one()
    assert row.input_tokens is None
    assert row.output_tokens is None
    assert row.total_tokens is None
    assert row.estimated_cost_usd is None
    assert row.success is False
    assert row.outcome == "timeout"


def test_mixed_success_and_unknown_failure_summary_is_explicitly_partial(ledger_db):
    spend_ledger.record(completed_response(), generation_stage="assess_patient_context")
    spend_ledger.record_aborted(stage="verify_complete_artifact", outcome="provider_error")
    _record_generation_usage(ledger_db, 1, 2, 3, spend_ledger.totals(), success=False)
    rows = ledger_db.query(LLMUsageLog).order_by(LLMUsageLog.id).all()
    assert len(rows) == 2
    assert float(rows[0].estimated_cost_usd) == pytest.approx(0.02)
    assert rows[1].estimated_cost_usd is None
    summary = get_cost_summary(ledger_db)
    assert summary["total_calls"] == 2
    assert summary["total_cost_usd"] == pytest.approx(0.02)
    assert summary["cost_is_partial"] is True
    assert summary["unknown_usage_calls"] == 1
    assert summary["by_provider"]["unknown"]["cost_is_partial"] is True


def test_known_price_with_missing_tokens_does_not_make_price_partial(ledger_db):
    spend_ledger.record_aborted(
        stage="verify_complete_artifact",
        outcome="timeout",
        estimated_cost_usd=0.01,
    )
    _record_failed_usage(ledger_db, 1, 2, 3, spend_ledger.totals())
    summary = get_cost_summary(ledger_db)
    assert summary["total_calls"] == 1
    assert summary["unknown_usage_calls"] == 1
    assert summary["cost_is_partial"] is False
    assert summary["total_cost_usd"] == pytest.approx(0.01)


def test_local_preflight_rejection_does_not_create_a_provider_usage_row(ledger_db):
    spend_ledger.record_aborted(
        stage="verify_complete_artifact",
        outcome="context_overflow",
        physical_call=False,
        input_tokens=0,
        output_tokens=0,
        estimated_cost_usd=0.0,
    )
    _record_generation_usage(ledger_db, 1, 2, 3, spend_ledger.totals(), success=False)
    assert ledger_db.query(LLMUsageLog).count() == 0


def test_flagged_truncation_is_billed_but_not_logged_as_success(ledger_db):
    spend_ledger.record(
        replace(completed_response(), truncated=True), generation_stage="assess_patient_context"
    )
    totals = spend_ledger.totals()
    _record_generation_usage(ledger_db, 1, 2, 3, totals, success=True)
    row = ledger_db.query(LLMUsageLog).one()
    assert row.success is False
    assert row.outcome == "truncated"
    assert float(row.estimated_cost_usd) == pytest.approx(0.02)
    assert totals["physical_calls"] == 1
    assert totals["aborted_calls"] == 1
