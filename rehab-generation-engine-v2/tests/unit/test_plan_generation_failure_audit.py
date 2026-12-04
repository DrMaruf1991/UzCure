"""Unit tests for the plan-generation failure-audit helper.

Covers three guarantees:
  1. a failed generation writes exactly one status="failed" row to ai_audit_logs;
  2. that row is PHI-free (the raw payload / case history is never persisted);
  3. the async entrypoint is defensive (a failing audit write never propagates,
     so it can't crash the worker or mask the original generation failure).

The helper lives in its own module specifically so these can run without
importing the worker's LLM-provider import chain.
"""

import asyncio
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.database import Base  # noqa: F401  (ensures model metadata is loaded)
from app.models.ai_audit_log import AIAuditLog
from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
from app.features.plan_generation.jobs import failure_audit
from app.features.plan_generation.jobs.failure_audit import (
    write_failure_audit,
    audit_failure,
    GENERATION_FAILED_ACTION,
)
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    # AIAuditLog has no FKs/relationships, so its table stands alone.
    create_tables(engine, AIAuditLog)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    s = Session()
    try:
        yield s
    finally:
        s.close()


def test_write_failure_audit_writes_one_failed_row(db):
    write_failure_audit(
        db,
        payload={"patient_id": 7, "doctor_id": 3},
        job_id="job-abc",
        code="JOB_TIMEOUT",
        message="Generation exceeded 300s.",
    )

    rows = db.query(AIAuditLog).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.status == "failed"
    assert row.action_type == GENERATION_FAILED_ACTION
    assert row.patient_id == 7
    assert row.doctor_id == 3
    assert "JOB_TIMEOUT" in (row.error_message or "")
    assert row.audit_id  # writer assigned a uuid


def test_failure_audit_row_is_phi_free(db):
    # The payload carries (simulated) PHI that must NOT reach the audit ledger,
    # because ai_audit_logs JSON columns are not encrypted at rest.
    write_failure_audit(
        db,
        payload={
            "patient_id": 7,
            "doctor_id": 3,
            "case_history": "PHI_SECRET diagnosis and medications",
            "free_text": "PHI_SECRET clinician note",
        },
        job_id="job-xyz",
        code="DDI_BLOCK",
        message="blocked",
    )

    row = db.query(AIAuditLog).one()
    # input_data holds only the job id, failure code and the LLM contract version (a
    # constant, ledger E2-9) — never the payload.
    assert row.input_data == {"job_id": "job-xyz", "failure_code": "DDI_BLOCK",
                              "contract_version": CONTRACT_VERSION}
    # Defense-in-depth: the PHI marker appears in none of the persisted columns.
    blob = json.dumps(
        {
            "input_data": row.input_data,
            "input_summary": row.input_summary,
            "output_data": row.output_data,
            "error_message": row.error_message,
        }
    )
    assert "PHI_SECRET" not in blob


def test_audit_failure_swallows_write_errors(db, monkeypatch):
    # If the underlying write raises, the async entrypoint must NOT propagate:
    # a failed audit write may never crash the worker.
    def _boom(*args, **kwargs):
        raise RuntimeError("audit sink down")

    monkeypatch.setattr(failure_audit, "write_failure_audit", _boom)

    # Completes without raising...
    asyncio.run(
        audit_failure(
            db,
            payload={"patient_id": 1, "doctor_id": 1},
            job_id="job-boom",
            code="UNEXPECTED_ERROR",
            message="x",
        )
    )
    # ...and nothing was written.
    assert db.query(AIAuditLog).count() == 0
