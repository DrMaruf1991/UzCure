"""At most one queued or running generation per patient and clinic (program C6)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import Response
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers every mapper the models refer to
from app.core.exception_handler import AppException
from app.features.plan_generation.api import routes
from app.features.plan_generation.api.routes import _hash_payload
from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.features.plan_generation.infrastructure import request_receipts
from app.features.plan_generation.infrastructure.request_receipts import (
    EnqueuedSubmission,
    PatientGenerationInFlight,
    enqueue_submission,
)
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_request_receipt import PlanGenerationRequestReceipt
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    # StaticPool + check_same_thread=False: enqueue works through db_in_thread.
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
            PlanGenerationEpisode.__table__,
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            PlanGenerationRequestReceipt.__table__,
            PlanGenerationCall.__table__,
        ],
    )
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


async def _submit(
    db, *, doctor_id: int = 7, case: str = "Right knee replacement, day 5: seventy year old man, weight bearing as tolerated, pain four of ten, walking with a frame, cleared for early mobilisation.", key: str | None = None
):
    async def prepare():
        payload = {
            "patient_id": 1,
            "doctor_id": doctor_id,
            "clinic_id": 1,
            "case_history_text": case,
            "output_language": "en",
        }
        return payload, _hash_payload(payload)

    return await enqueue_submission(
        db,
        doctor_id=doctor_id,
        clinic_id=1,
        idempotency_key=key,
        client_request_hash=_hash_payload({"case": case, "doctor": doctor_id}),
        prepare_payload=prepare,
    )


async def test_a_different_request_for_a_patient_in_flight_joins_that_job(db):
    first = await _submit(db)
    second = await _submit(db, case="Right knee replacement, day 5. Pain now 6/10.")
    assert first.created and not first.joined
    assert not second.created and second.joined
    assert second.job_id == first.job_id
    assert db.query(PlanGenerationJob).count() == 1


async def test_another_doctors_request_for_a_patient_in_flight_joins_it(db):
    """Owner decision RC-6 (C6): a colleague joins the running generation."""
    first = await _submit(db)
    second = await _submit(db, doctor_id=8, case="A second doctor, the same patient.")
    assert second.joined and not second.created and second.job_id == first.job_id
    assert db.query(PlanGenerationJob).count() == 1
    assert request_receipts.colleague_has_joined(db, job_id=first.job_id, doctor_id=8)


async def test_another_doctor_never_joins_an_approval_in_progress(db):
    first = await _submit(db)
    db.get(PlanGenerationJob, first.job_id).status = "approving"
    db.commit()
    with pytest.raises(PatientGenerationInFlight):
        await _submit(db, doctor_id=8, case="A second doctor, the same patient.")


async def test_a_finished_generation_does_not_block_the_next(db):
    first = await _submit(db)
    db.get(PlanGenerationJob, first.job_id).status = "succeeded"
    db.commit()
    second = await _submit(db, case="A new question after the first plan.")
    assert second.created and second.job_id != first.job_id


def test_the_database_refuses_a_second_active_job_for_one_patient(db):
    for job_id, doctor_id in (("a", 7), ("b", 8)):
        db.add(
            PlanGenerationJob(
                id=job_id,
                doctor_id=doctor_id,
                clinic_id=1,
                patient_id=1,
                request_payload={},
                request_hash=job_id * 8,
                status="queued",
            )
        )
    with pytest.raises(IntegrityError):
        db.commit()


def _blind_first_look(monkeypatch):
    """The first in-flight read sees nothing, as if a writer skipped the lock."""
    real, calls = request_receipts._patient_in_flight, []

    def look(*args, **kwargs):
        calls.append(1)
        return None if len(calls) == 1 else real(*args, **kwargs)

    monkeypatch.setattr(request_receipts, "_patient_in_flight", look)
    return calls


async def test_the_unique_index_is_the_final_guard_and_the_retry_joins(db, monkeypatch):
    first = await _submit(db)
    calls = _blind_first_look(monkeypatch)
    second = await _submit(db, case="Right knee replacement, day 5. Pain now 6/10.")
    assert len(calls) == 2, "the index refused the insert and the retry looked again"
    assert second.joined and second.job_id == first.job_id
    assert db.query(PlanGenerationJob).count() == 1


async def test_the_unique_index_is_the_final_guard_and_a_colleagues_retry_joins(
    db, monkeypatch
):
    first = await _submit(db)
    calls = _blind_first_look(monkeypatch)
    second = await _submit(db, doctor_id=8, case="A second doctor, the same patient.")
    assert len(calls) == 2, "the index refused the insert and the retry looked again"
    assert second.joined and second.job_id == first.job_id
    assert db.query(PlanGenerationJob).count() == 1


async def test_a_replayed_joined_submission_is_still_joined(db):
    first = await _submit(db, key="tab-a")
    changed = "Right knee replacement, day 5. Pain now 6/10."
    joined = await _submit(db, key="tab-b", case=changed)
    replay = await _submit(db, key="tab-b", case=changed)
    assert joined.joined and replay.joined and not replay.created
    assert replay.job_id == joined.job_id == first.job_id
    assert not (await _submit(db, key="tab-a")).joined


async def test_a_joined_receipt_reads_back_as_post_jobs_answered_it(db, monkeypatch):
    """GET /job-receipts answers a joined submission joined, as POST /jobs does."""
    first = await _submit(db, key="tab-a")
    await _submit(db, key="tab-b", case="Right knee replacement, day 5. Pain now 6/10.")
    monkeypatch.setattr(routes, "assert_patient_access", lambda *args: None)

    async def read(key):
        answer = await routes.get_submission_receipt(
            patient_id=1,
            idempotency_key=key,
            db=db,
            current_user=SimpleNamespace(id=7, role="doctor"),
            clinic_id=1,
        )
        return answer.model_dump()

    assert await read("tab-b") == {
        "job_id": first.job_id,
        "status": "queued",
        "replayed": False,
        "documents_not_attached": [],
        "joined": True,
        "reused": False,
    }
    assert await read("tab-a") == {
        "job_id": first.job_id,
        "status": "queued",
        "replayed": True,
        "joined": False,
        "reused": False,
        "documents_not_attached": [],
    }


def _enqueue_route(monkeypatch, outcome):
    """Call the route directly, as FastAPI would, with the enqueue outcome stubbed."""

    async def enqueue(*args, **kwargs):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(routes, "assert_patient_access", lambda *args: None)
    monkeypatch.setattr(routes, "enqueue_submission", enqueue)
    response = Response()
    response.status_code = None  # FastAPI's injected sub-response starts unset
    body = GeneratePlanRequestDTO(
        patient_id=1, case_history_text="Right knee replacement, day 5: seventy year old man, weight bearing as tolerated, pain four of ten, walking with a frame, cleared for early mobilisation.", output_language="en"
    )
    result = asyncio.run(
        routes.enqueue_plan_job(
            request=None,
            body=body,
            response=response,
            idempotency_key=None,
            db=object(),
            current_user=SimpleNamespace(id=7, role="doctor"),
            clinic_id=1,
        )
    )
    return result, response


def test_another_doctors_generation_in_flight_answers_409_with_its_code(monkeypatch):
    with pytest.raises(AppException) as exc:
        _enqueue_route(monkeypatch, PatientGenerationInFlight("in flight for another doctor"))
    assert exc.value.status_code == 409
    assert exc.value.code == "PATIENT_GENERATION_IN_PROGRESS"


def test_a_joined_submission_answers_200(monkeypatch):
    result, response = _enqueue_route(monkeypatch, EnqueuedSubmission("job-1", False, joined=True))
    assert response.status_code == 200
    assert result.job_id == "job-1" and result.joined and not result.replayed


def test_the_enqueue_route_documents_its_joined_and_refused_answers():
    route = next(
        r
        for r in routes.router.routes
        if getattr(r, "path", None) == "/jobs" and "POST" in getattr(r, "methods", ())
    )
    assert {200, 409} <= set(route.responses)
