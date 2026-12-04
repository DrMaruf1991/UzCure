"""Physical identity makes monitoring replay idempotent without guessed lineage."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.llm_usage_log import LLMUsageLog
from app.services.monitoring import log_llm_usage
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    create_tables(engine, LLMUsageLog)
    with Session(engine) as session:
        yield session
    engine.dispose()


def write(db, outcome, *, call_id=41):
    known = outcome == "completed"
    log_llm_usage(db, provider="fixture", model="fixture", input_tokens=10 if known else None,
                  output_tokens=20 if known else None, estimated_cost_usd=.03 if known else None,
                  latency_ms=10, job_id="job", attempt_no=1, stage="assess", outcome=outcome,
                  success=known, physical_call_id=call_id)


@pytest.mark.parametrize("states", [("pending", "completed", "pending"), ("completed", "completed")])
def test_replay_has_one_row_and_stale_pending_cannot_erase_completion(db, states):
    for state in states:
        write(db, state)
    row = db.query(LLMUsageLog).one()
    assert row.physical_call_id == 41
    assert row.outcome == "completed"
    assert row.input_tokens == 10
    assert row.total_tokens == 30
    assert float(row.estimated_cost_usd) == .03
    assert row.success is True


def test_unknown_pending_replay_preserves_nulls(db):
    write(db, "pending")
    write(db, "pending")
    row = db.query(LLMUsageLog).one()
    assert row.input_tokens is row.output_tokens is row.estimated_cost_usd is None


def test_two_actual_dispatch_ids_are_two_calls_even_with_identical_usage(db):
    write(db, "completed", call_id=41)
    write(db, "completed", call_id=42)
    assert db.query(LLMUsageLog).count() == 2


def test_legacy_rows_keep_null_identity_and_are_not_guessed(db):
    import app.models  # noqa: F401
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_generation_call import PlanGenerationCall
    from app.features.plan_generation.infrastructure.usage_reconciliation import reconcile_canonical_job_usage
    create_tables(db.get_bind(), PlanGenerationJob)
    create_tables(db.get_bind(), PlanGenerationCall)
    db.add(PlanGenerationJob(id="job", doctor_id=1, patient_id=2, clinic_id=3,
                            request_hash="hash", request_payload={}, status="failed"))
    db.add(PlanGenerationCall(id=41, job_id="job", attempt_no=1, stage="assess", outcome="completed"))
    db.commit()
    write(db, "completed", call_id=None)
    report = reconcile_canonical_job_usage(db, job_id="job")
    assert report == {"linked_calls": 0, "legacy_ambiguous_calls": 1}
    assert db.query(LLMUsageLog).one().physical_call_id is None
    from app.services.monitoring import get_cost_summary
    summary = get_cost_summary(db)
    assert summary["legacy_unlinked_calls"] == 1
    assert summary["cost_is_partial"] is False  # Reported prices are known.
    assert summary["ledger_coverage_incomplete"] is True  # Physical lineage is not.


@pytest.mark.parametrize('outcome', ['context_overflow', 'budget_refused'])
def test_local_refusal_is_not_inserted_as_a_physical_evaluation_call(db, outcome):
    from app.models.plan_generation_call import PlanGenerationCall
    from app.features.plan_generation.infrastructure.usage_reconciliation import reconcile_canonical_evaluation_usage
    create_tables(db.get_bind(), PlanGenerationCall)
    db.add(PlanGenerationCall(job_id='eval:refusal', attempt_no=1, stage='assess', outcome=outcome,
                             input_tokens=0, output_tokens=0, estimated_cost_usd=0))
    db.commit()
    assert reconcile_canonical_evaluation_usage(db, ledger_key='eval:refusal')['linked_calls'] == 0
    assert db.query(LLMUsageLog).count() == 0


def test_reservation_basis_survives_canonical_write_and_unknown_replay(db):
    log_llm_usage(db,provider="openai",model="fixture",input_tokens=1000,output_tokens=500,
                  estimated_cost_usd=.7,latency_ms=10,physical_call_id=51,outcome="timeout",
                  usage_basis="reserved_estimate")
    row=db.query(LLMUsageLog).one()
    assert row.usage_basis == "reserved_estimate"
    log_llm_usage(db,provider="openai",model="fixture",input_tokens=None,output_tokens=None,
                  estimated_cost_usd=None,latency_ms=10,physical_call_id=51,outcome="timeout")
    db.refresh(row)
    assert row.usage_basis == "reserved_estimate"
    from app.services.monitoring import get_cost_summary
    summary=get_cost_summary(db)
    assert summary["estimated_usage_calls"] == 1
    assert summary["by_provider"]["openai"]["estimated_usage_calls"] == 1
