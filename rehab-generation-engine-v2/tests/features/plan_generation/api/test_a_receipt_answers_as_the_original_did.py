"""A recovered submission acknowledgement answers exactly as the original did (gap 1, v2-api-contract).

POST /jobs answers an identical request whose plan succeeded with 200 `{reused: true}` (HX C-C4). When
that reply is lost, the client recovers it through GET /job-receipts/{patient_id} or by replaying the
same Idempotency-Key. Both read the durable receipt; before this fix the receipt recorded the reused
job's own request hash, so it was indistinguishable from the receipt of a job this key created and the
recovered answer read `replayed: true, reused: false` (routes.py get_submission_receipt omitted the
field; request_receipts._receipt / read_submission_receipt classified only `joined`).

Same harness as test_identical_input_returns_its_plan.py: the real POST /jobs and GET /job-receipts
handlers, the real enqueue_submission and job repository on SQLite.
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
from app.features.plan_generation.api import routes
from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.models.plan_generation_job import PlanGenerationJob
from tests.support import create_sqlite_schema

CASE = (
    "Right knee replacement, day 5: seventy year old man, weight bearing as tolerated, "
    "pain four of ten, walking with a frame, cleared for early mobilisation."
)
DOCTOR = SimpleNamespace(id=7, role="doctor")


@pytest.fixture
def world(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_sqlite_schema(engine)
    session = sessionmaker(bind=engine)()
    scheduled: list[str] = []

    async def snapshot(db, *, patient_id, **_):
        return {}

    monkeypatch.setattr(routes, "assemble_patient360_snapshot", snapshot)
    monkeypatch.setattr(routes, "assert_patient_access", lambda *args: None)
    monkeypatch.setattr(routes, "_assert_within_plan_limit", lambda *args: None)
    monkeypatch.setattr(routes, "schedule_job", lambda job_id, payload: scheduled.append(job_id))
    yield SimpleNamespace(db=session, scheduled=scheduled)
    session.close()
    engine.dispose()


def generate(world, *, key):
    response = Response()
    response.status_code = None
    body = GeneratePlanRequestDTO(patient_id=1, case_history_text=CASE, output_language="en")
    result = asyncio.run(
        routes.enqueue_plan_job(
            request=None, body=body, response=response, idempotency_key=key,
            db=world.db, current_user=DOCTOR, clinic_id=1,
        )
    )
    return result, (response.status_code or 202)


def receipt(world, *, key):
    return asyncio.run(
        routes.get_submission_receipt(
            patient_id=1, idempotency_key=key, db=world.db, current_user=DOCTOR, clinic_id=1
        )
    )


def _succeed(world, job_id):
    from app.features.plan_generation.engine_identity import CONTRACT_VERSION

    job = world.db.get(PlanGenerationJob, job_id)
    job.status = "succeeded"
    from app.features.plan_generation.infrastructure.candidate_checkpoint import candidate_contract_hash

    job.result_json = {"__meta": {"artifact": {"contract_version": CONTRACT_VERSION, "candidate_contract_hash": candidate_contract_hash()}, "safety": {}}}
    world.db.commit()


def _fields(answer):
    return {name: getattr(answer, name) for name in ("job_id", "status", "replayed", "joined", "reused")}


def test_a_lost_reused_answer_is_recovered_as_reused_through_the_receipt(world):
    first, _ = generate(world, key="first-intent")
    _succeed(world, first.job_id)
    original, code = generate(world, key="second-intent")
    assert (original.reused, original.replayed, code) == (True, False, 200)

    recovered = receipt(world, key="second-intent")
    assert _fields(recovered) == _fields(original), "the receipt read a reused answer as a replay"


def test_replaying_the_reused_key_answers_reused_with_no_new_run(world):
    first, _ = generate(world, key="first-intent")
    _succeed(world, first.job_id)
    original, _ = generate(world, key="second-intent")
    replay, code = generate(world, key="second-intent")
    assert _fields(replay) == _fields(original)
    assert code == 200
    assert world.scheduled == [first.job_id]


def test_the_receipt_of_a_created_job_still_reads_as_a_replay_of_it(world):
    created, _ = generate(world, key="first-intent")
    recovered = receipt(world, key="first-intent")
    assert (recovered.job_id, recovered.replayed, recovered.joined, recovered.reused) == (
        created.job_id, True, False, False,
    )


def test_the_receipt_of_a_created_job_names_the_documents_it_did_not_attach(world):
    created, _ = generate(world, key="first-intent")
    job = world.db.get(PlanGenerationJob, created.job_id)
    # What the route records when an attached document could not be read (routes.py
    # _language_and_documents -> payload["documents_not_attached"]).
    job.request_payload = {**job.request_payload, "documents_not_attached": [41, 42]}
    world.db.commit()
    assert receipt(world, key="first-intent").documents_not_attached == [41, 42]


def test_policy_removed_after_admission_does_not_break_receipt_replay(world, monkeypatch):
    from app.features.plan_generation.infrastructure import configured_policy
    first, _ = generate(world, key="policy-replay-key-123456")
    def refused():
        raise ValueError("policy no longer available")
    monkeypatch.setattr(configured_policy, "admitted_policy_identity", refused)
    again, _ = generate(world, key="policy-replay-key-123456")
    assert again.job_id == first.job_id
    assert again.replayed is True
    assert len(world.scheduled) == 1
