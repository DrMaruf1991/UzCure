"""Worker cost-governance write: a completed generation MUST persist one
`llm_usage_logs` row so the admin cost dashboards + 24h alert job see the
platform's primary LLM spend (previously `log_llm_usage` had zero callers and
the table stayed empty for plan generation).

Verifies BOTH directions: a successful outcome writes an accurate row, and the
write is best-effort — a DB failure in the usage-log path never propagates out
of `_record_plan_usage` (it can't fail a job the doctor already succeeded).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.jobs.worker import (
    _provider_for_model,
    _record_generation_usage,
)
from app.features.plan_generation.application import spend_ledger
from app.models.llm_usage_log import LLMUsageLog
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_DID = 7788
_PID = 991


@pytest.fixture
def db():
    create_tables(engine, [LLMUsageLog.__table__])
    session = SessionLocal()
    seed(session, clinics=[_CID])
    session.query(LLMUsageLog).filter(LLMUsageLog.user_id == _DID).delete()
    session.commit()
    try:
        yield session
    finally:
        session.query(LLMUsageLog).filter(LLMUsageLog.user_id == _DID).delete()
        session.commit()
        session.close()


def _response(model="claude-opus-4-8"):
    return SimpleNamespace(
        model=model,
        input_tokens=1200,
        output_tokens=800,
        latency_ms=4200,
        estimated_cost_usd=0.026,
    )


def _cmd():
    return SimpleNamespace(doctor_id=_DID, patient_id=_PID)


@pytest.mark.parametrize(
    "model,expected",
    [
        ("claude-opus-4-8", "anthropic"),
        ("claude-sonnet-4-6", "anthropic"),
        ("gpt-5.4", "openai"),
        ("o3-mini", "openai"),
        ("gemini-2.5-pro", "gemini"),
        ("mystery-model", "unknown"),
        ("", "unknown"),
    ],
)
def test_provider_for_model(model, expected):
    assert _provider_for_model(model) == expected


# Spend must name the clinic that incurred it: llm_usage_logs.clinic_id existed
# in the database but not in the model, so every row was written NULL and no
# query could attribute a dollar to a tenant.
_CID = 1


def test_records_a_usage_row(db):
    spend_ledger.begin()
    spend_ledger.record(_response())
    _record_generation_usage(
        db, _DID, _PID, _CID, spend_ledger.totals(), success=True
    )
    row = db.query(LLMUsageLog).filter(LLMUsageLog.user_id == _DID).one()
    assert row.provider == "anthropic"
    assert row.model == "claude-opus-4-8"
    assert row.input_tokens == 1200
    assert row.output_tokens == 800
    assert row.total_tokens == 2000
    assert float(row.estimated_cost_usd) == pytest.approx(0.026)
    assert row.latency_ms == 4200
    assert row.patient_id == _PID
    assert row.endpoint == "plan_v2"
    assert row.clinic_id == _CID
    assert row.success is True


def test_write_failure_never_propagates(db):
    """A malformed call entry cannot fail a clinically completed generation."""
    totals = {
        "call_entries": [{"model": object(), "input_tokens": object()}],
    }
    _record_generation_usage(db, _DID, _PID, _CID, totals, success=True)  # must not raise
    # And nothing was written for this doctor.
    assert db.query(LLMUsageLog).filter(LLMUsageLog.user_id == _DID).count() == 0
