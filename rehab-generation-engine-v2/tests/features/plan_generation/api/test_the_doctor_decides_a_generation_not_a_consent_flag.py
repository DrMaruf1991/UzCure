"""No patient consent flag gates a rehab generation; the doctor confirms every plan before the patient sees it.

Owner decision 2026-10-04 ("Remove patient AI consent withdrawn ... Dr always approve clinically"), which
reversed ledger DA-9 (50f2cfb, dd81a96: POST /jobs and the worker refused a patient whose consent row was
withdrawn), and owner decision 2026-10-09, which removed the patient consent-for-AI feature end to end (alembic
v1214 drops its table). Doctor authority decides: through the real POST /jobs handler, admission and request
receipts on SQLite, a patient with no consent record of any kind gets a generation, and the worker reads no
consent before it dispatches. What the patient may see afterwards is the doctor's confirmation (tests/api/
test_a_generated_plan_reaches_the_patient_only_after_the_doctor_confirms_it.py).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.features.plan_generation.api import routes
from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.models.plan_generation_job import PlanGenerationJob
from tests.support import create_sqlite_schema

CASE = (
    "Right knee replacement, day 5: seventy year old man, weight bearing as tolerated, "
    "pain four of ten, walking with a frame, cleared for early mobilisation."
)


@pytest.fixture
def db(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_sqlite_schema(engine)
    session = sessionmaker(bind=engine)()

    async def snapshot(*_, **__):
        return {}

    monkeypatch.setattr(routes, "assemble_patient360_snapshot", snapshot)
    monkeypatch.setattr(routes, "assert_patient_access", lambda *args: None)
    monkeypatch.setattr(routes, "_assert_within_plan_limit", lambda *args: None)
    monkeypatch.setattr(routes, "schedule_job", lambda job_id, payload: None)
    yield session
    session.close()
    engine.dispose()


def _generate(db, *, patient_id):
    response = Response()
    response.status_code = None
    body = GeneratePlanRequestDTO(patient_id=patient_id, case_history_text=CASE, output_language="en")
    return asyncio.run(
        routes.enqueue_plan_job(
            request=None, body=body, response=response, idempotency_key=None, db=db,
            current_user=SimpleNamespace(id=7, role="doctor"), clinic_id=1,
        )
    )


def test_a_patient_with_no_consent_record_gets_a_generation(db):
    accepted = _generate(db, patient_id=1)

    assert accepted.status == "queued" and not accepted.joined
    assert db.query(PlanGenerationJob).filter(PlanGenerationJob.patient_id == 1).count() == 1


def test_the_worker_reads_no_consent_before_it_dispatches():
    from pathlib import Path

    import app.features.plan_generation.jobs.worker as worker

    source = Path(worker.__file__).read_text(encoding="utf-8")
    assert "consent" not in source.lower(), "the worker must not gate a generation on a consent record"
