"""Real PostgreSQL timezone/Decimal parity between early and body validators."""

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.db.database import SessionLocal, engine, get_db
from app.features.plan_generation.api.routes import router
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.api.test_poll_is_cheap import _assert_full_read_purposes, _counting
from tests._reference_rows import seed

pytestmark = pytest.mark.skipif(
    "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
    reason="Requires isolated PostgreSQL",
)


def test_joined_and_body_snapshots_have_identical_validators_until_ledger_changes():
    with SessionLocal() as db:
        seed(db, clinics=[11], users=[7])
        db.add(
            PlanGenerationJob(
                id="pg-etag-job",
                doctor_id=7,
                clinic_id=11,
                request_payload={"output_language": "en"},
                request_hash="etag-test",
                status="running",
                progress_step="assess_patient_context",
                worker_id="test-worker",
                heartbeat_at=datetime.now(timezone.utc),
            )
        )
        db.add(
            PlanGenerationCall(
                job_id="pg-etag-job",
                stage="assess_patient_context",
                attempt_no=1,
                prompt_sha="pg-etag-call",
                outcome="pending",
                started_at=datetime(2026, 9, 24, 10, 0, tzinfo=timezone(timedelta(hours=5))),
                estimated_cost_usd=Decimal("0.123456"),
            )
        )
        db.commit()

    def session():
        with SessionLocal() as db:
            yield db

    app = FastAPI()
    app.include_router(router, prefix="/api/plans")
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(
        id=7, role="doctor"
    )
    app.dependency_overrides[get_current_clinic_id] = lambda: 11
    client = TestClient(app)

    def read(headers=None):
        statements, listener = _counting(engine)
        try:
            response = client.get("/api/plans/jobs/pg-etag-job", headers=headers or {})
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
        if response.status_code == 304:
            assert len(selects) == 2, selects
        else:
            # The full read's statement inventory is declared once, beside the SQLite poll tests
            # (DB-2 added the checkpoint-entry read; no clinical_stage event yet -> legacy fallback).
            _assert_full_read_purposes(selects)
        assert not [
            s for s in statements if s.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE"))
        ]
        return response

    first = read()
    assert first.status_code == 200, first.text
    assert first.json()["condition"]["reserved_calls"] == 1
    assert read({"If-None-Match": first.headers["ETag"]}).status_code == 304
    with SessionLocal() as db:
        version = db.get(PlanGenerationJob, "pg-etag-job").updated_at
        call = db.query(PlanGenerationCall).filter_by(job_id="pg-etag-job").one()
        call.outcome = "completed"
        call.ended_at = datetime(2026, 9, 24, 10, 1, tzinfo=timezone(timedelta(hours=5)))
        call.latency_ms = 60000
        call.input_tokens = 10
        call.output_tokens = 5
        db.commit()
        assert db.get(PlanGenerationJob, "pg-etag-job").updated_at == version
    changed = read({"If-None-Match": first.headers["ETag"]})
    assert changed.status_code == 200
    assert changed.headers["ETag"] != first.headers["ETag"]
    assert changed.json()["stage_usage"]["assess_patient_context"]["pending_calls"] == 0
    assert read({"If-None-Match": changed.headers["ETag"]}).status_code == 304
