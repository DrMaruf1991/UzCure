"""A Generate that joins the patient's running generation captures no chart (RC-7).

RC-7: enqueue_submission prepared the request (the full Patient360 snapshot)
before it looked for the patient's running generation, so every join (C6)
assembled a snapshot and threw it away.

Driven through the real POST /jobs handler, the real enqueue_submission and
job repository on SQLite; only the chart capture is counted and the worker
schedule recorded.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers every mapper the models refer to
from app.db.database import Base
from app.features.plan_generation.api import routes
from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_request_receipt import PlanGenerationRequestReceipt
from tests.support import create_sqlite_schema

CASE = (
    "Right knee replacement, day 5: seventy year old man, weight bearing as tolerated, "
    "pain four of ten, walking with a frame, cleared for early mobilisation."
)


@pytest.fixture
def world(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_sqlite_schema(engine)
    session = sessionmaker(bind=engine)()
    captured: list[int] = []
    scheduled: list[str] = []

    async def snapshot(db, *, patient_id, **_):
        captured.append(patient_id)
        return {}

    monkeypatch.setattr(routes, "assemble_patient360_snapshot", snapshot)
    monkeypatch.setattr(routes, "assert_patient_access", lambda *args: None)
    monkeypatch.setattr(routes, "_assert_within_plan_limit", lambda *args: None)
    monkeypatch.setattr(routes, "schedule_job", lambda job_id, payload: scheduled.append(job_id))
    yield SimpleNamespace(db=session, captured=captured, scheduled=scheduled)
    session.close()
    engine.dispose()


def generate(world, *, doctor_id=7, case=CASE, key=None):
    response = Response()
    response.status_code = None
    body = GeneratePlanRequestDTO(
        patient_id=1, case_history_text=case, output_language="en"
    )
    result = asyncio.run(
        routes.enqueue_plan_job(
            request=None,
            body=body,
            response=response,
            idempotency_key=key,
            db=world.db,
            current_user=SimpleNamespace(id=doctor_id, role="doctor"),
            clinic_id=1,
        )
    )
    return result, (response.status_code or 202)


def _set_status(world, job_id, status):
    world.db.get(PlanGenerationJob, job_id).status = status
    world.db.commit()


# ── RC-7 ──────────────────────────────────────────────────────────────────


def test_a_join_never_captures_the_chart(world):
    first, _ = generate(world)
    assert world.captured == [1]
    joined, code = generate(world, case=CASE + " Pain now six of ten.")
    assert joined.joined and joined.job_id == first.job_id and code == 200
    colleague, _ = generate(world, doctor_id=8, case=CASE + " A colleague asks.")
    assert colleague.joined and colleague.job_id == first.job_id
    assert world.captured == [1], "a join assembled a Patient360 snapshot and discarded it"
    assert world.db.query(PlanGenerationJob).count() == 1


def test_a_keyed_join_replays_as_joined(world):
    first, _ = generate(world, key="tab-a")
    joined, _ = generate(world, case=CASE + " Pain now six of ten.", key="tab-b")
    replay, _ = generate(world, case=CASE + " Pain now six of ten.", key="tab-b")
    assert joined.joined and replay.joined and replay.job_id == first.job_id
    assert world.captured == [1]
