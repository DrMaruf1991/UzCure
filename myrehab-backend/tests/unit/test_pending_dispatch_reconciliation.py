"""A late result authorizes same-job recovery only through exact durable proof."""
from copy import deepcopy

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.database import Base
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    SqlCandidateCheckpoint, reconciled_pending_document, reset_for_retry,
)
from tests.unit.test_candidate_durable_recovery import SCHEMA, response


@pytest.fixture
def pending_job():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[PlanGenerationJob.__table__,
                            PlanGenerationCall.__table__, PlanGenerationEvent.__table__])
    with Session(engine) as db:
        job = PlanGenerationJob(id="pending-job", patient_id=1, clinic_id=2, doctor_id=3,
                                request_hash="request", request_payload={}, status="failed")
        db.add(job)
        db.flush()
        cp = SqlCandidateCheckpoint(subject={"job_id": job.id, "patient_id": 1,
              "clinic_id": 2, "doctor_id": 3}, policy_hash="policy", worker_id="")
        document = cp._document(job)
        document["entries"] = {
            "llm:author_grounded_rehabilitation_plan:original": {
                "state": "pending", "stage": "author_grounded_rehabilitation_plan",
                "prompt_sha": "sent", "schema": SCHEMA, "episode_floor": 0, "attempts": 1,
            },
            "llm:assess_patient_context:done": {"state": "complete", "response": {"facts": []}},
        }
        job.candidate_checkpoint_json = document
        call = PlanGenerationCall(job_id=job.id, stage="author_grounded_rehabilitation_plan",
                                  prompt_sha="sent", outcome="completed",
                                  response_json=response().tool_input)
        db.add(call)
        db.commit()
        yield db, job, call
    engine.dispose()


def test_verified_receipt_resumes_without_mutating_persisted_document(pending_job):
    db, job, call = pending_job
    before = deepcopy(job.candidate_checkpoint_json)
    reconciled = reconciled_pending_document(db, job, policy_hash="policy")
    assert reconciled["entries"]["llm:author_grounded_rehabilitation_plan:original"]["call_id"] == call.id
    assert job.candidate_checkpoint_json == before
    kept, erased, start = reset_for_retry(reconciled, error_code="CANDIDATE_DISPATCH_UNRESOLVED",
                                         progress_step="author_grounded_rehabilitation_plan")
    assert kept == reconciled and erased == [] and start is None


@pytest.mark.parametrize("mismatch", ["clinic", "patient", "doctor", "request", "policy", "contract",
                                    "prompt", "stage", "floor", "schema", "outcome", "missing_sibling"])
def test_unproven_or_differently_bound_receipt_never_authorizes_retry(pending_job, mismatch):
    db, job, call = pending_job
    doc = deepcopy(job.candidate_checkpoint_json)
    record = doc["entries"]["llm:author_grounded_rehabilitation_plan:original"]
    if mismatch in {"clinic", "patient", "doctor"}:
        doc["identity"][mismatch + "_id"] = 99
    elif mismatch == "request":
        doc["identity"]["request_hash"] = "different"
    elif mismatch == "policy":
        doc["identity"]["policy_hash"] = "different"
    elif mismatch == "contract":
        doc["identity"]["contract_hash"] = "different"
    elif mismatch == "prompt":
        call.prompt_sha = "different"
    elif mismatch == "stage":
        call.stage = "verify_complete_artifact"
    elif mismatch == "floor":
        record["episode_floor"] = call.id
    elif mismatch == "schema":
        call.response_json = {"wrong": "payload"}
    elif mismatch == "outcome":
        call.outcome = "pending"
    elif mismatch == "missing_sibling":
        doc["entries"]["llm:verify_complete_artifact:pending"] = {
            **record, "stage": "verify_complete_artifact", "prompt_sha": "other",
        }
    job.candidate_checkpoint_json = doc
    db.flush()
    assert reconciled_pending_document(db, job, policy_hash="policy") is None
