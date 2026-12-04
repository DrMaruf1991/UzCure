"""The combined request retains the same durable accounting and recovery contracts.

These checks cover the earliest wrong states found in the 3bb3cfc2 gate;
they do not establish clinical safety or authorize experimental delivery.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.db.database import SessionLocal
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.generation_condition import LOGICAL_CALL_2
from app.features.plan_generation.application.generation_strategy import SINGLE_REQUEST_STAGE, stages_for
from app.features.plan_generation.infrastructure import candidate_checkpoint as ck
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.infrastructure.test_every_physical_call_records_its_reason import (
    _JOB, _Leaf, _request, _response, running_job,  # noqa: F401 - fixture
)


def test_the_combined_request_records_a_purpose_and_logical_owner(running_job):  # noqa: F811
    with SessionLocal() as session:
        job = session.get(PlanGenerationJob, _JOB)
        job.generation_strategy = "single_llm"
        job.request_payload = {"generation_strategy": "single_llm"}
        session.commit()
    call_ledger.begin(_JOB, 1, generation_stages=stages_for("single_llm"))
    provider = RecordingLLMProvider(_Leaf([_response()]), record_artifacts=False)
    asyncio.run(provider.call_with_tool(_request(SINGLE_REQUEST_STAGE)))
    with SessionLocal() as session:
        row = session.query(PlanGenerationCall).filter_by(job_id=_JOB).one()
        assert row.logical_call == 2
        assert row.call_reason and not row.call_reason.startswith("stage ")


def test_a_combined_response_rejected_as_content_is_not_replayed_on_retry():
    combined = f"llm:{SINGLE_REQUEST_STAGE}:a"
    verify = "llm:verify_complete_artifact:b"
    document = {"entries": {combined: {"state": "complete"}, verify: {"state": "complete"}}}
    planned, resets, start = ck.reset_for_retry(
        document, error_code="CANDIDATE_TECHNICAL_FAILURE:MISSING_REQUIRED_FIELDS",
        progress_step=SINGLE_REQUEST_STAGE,
    )
    assert start == LOGICAL_CALL_2
    assert {row["key"] for row in resets} == {combined, verify}
    assert planned["entries"] == {}


@pytest.mark.parametrize("state", ["pending", "interrupted"])
def test_unknown_combined_dispatch_is_preserved_until_a_receipt_exists(state):
    key = f"llm:{SINGLE_REQUEST_STAGE}:a"
    document = {"entries": {key: {"state": state, "call_id": 7}}}
    planned, resets, start = ck.reset_for_retry(
        document, error_code="CANDIDATE_TECHNICAL_FAILURE:MISSING_REQUIRED_FIELDS",
        progress_step=SINGLE_REQUEST_STAGE,
    )
    assert planned == document and resets == [] and start is None


def test_each_unsearched_experiment_question_is_named_by_its_supplied_words():
    pipeline = object.__new__(CandidatePipeline)
    run = SimpleNamespace(strategy="single_llm", assessment={"evidence_queries": [
        {"query_id": "q1", "intervention": "first supplied question", "condition": "first supplied context"},
        {"query_id": "q2", "intervention": "second supplied question", "condition": "second supplied context"},
    ]}, outcome=SimpleNamespace(findings=[]))
    assert asyncio.run(pipeline._skip_external_evidence_single_request(run))
    finding = run.outcome.findings[0]
    assert finding["paths"] == ["q1", "q2"]
    assert finding["subjects"] == {
        "q1": {"text": "first supplied question — first supplied context", "source": "evidence"},
        "q2": {"text": "second supplied question — second supplied context", "source": "evidence"},
    }
    assert run.pack == [] and run.medication_label_requests == []
