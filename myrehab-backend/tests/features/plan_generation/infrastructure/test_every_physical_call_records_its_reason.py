"""Every physical provider request records a demonstrable, PHI-free reason.

Owner rule (2026-09-29): LLM usage is scarce; each external call must have a
reason. The ledger recorded stage, model, tokens, cache use and latency but no
reason, so a repair, a recheck or a technical retry had to be reconstructed
from the job's gates.
"""

from __future__ import annotations

import asyncio

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.ports import LLMRequest, LLMResponse
from app.features.plan_generation.infrastructure.call_recorder import (
    STAGE_PURPOSE,
    RecordingLLMProvider,
    call_reason,
)
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob

_JOB = "call-reason-job"


class _Leaf:
    def __init__(self, outcomes):
        self.outcomes = iter(outcomes)

    async def call_with_tool(self, request):
        result = next(self.outcomes)
        if isinstance(result, BaseException):
            raise result
        return result


def _response():
    return LLMResponse(tool_input={"ok": True}, raw_text="", input_tokens=10, output_tokens=5,
                       cache_read_tokens=0, cache_creation_tokens=0, latency_ms=1, estimated_cost_usd=0.0,
                       model="stub-model")


def _request(stage, detail=None):
    return LLMRequest(system=[], user_message="{}", tool_schema={}, tool_name="t",
                      generation_stage=stage, call_reason=detail)


@pytest.fixture
def running_job():
    PlanGenerationJob.__table__.create(bind=engine, checkfirst=True)
    PlanGenerationCall.__table__.create(bind=engine, checkfirst=True)
    with SessionLocal() as s:
        s.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).delete()
        s.query(PlanGenerationJob).filter(PlanGenerationJob.id == _JOB).delete()
        s.add(PlanGenerationJob(id=_JOB, doctor_id=7, clinic_id=3, patient_id=5, request_payload={},
                                request_hash="call-reason", status="running", worker_id=get_worker_id(), attempt_count=1))
        s.commit()
    call_ledger.begin(_JOB, 1)
    yield
    call_ledger._CONTEXT.set(None)
    with SessionLocal() as s:
        s.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).delete()
        s.query(PlanGenerationJob).filter(PlanGenerationJob.id == _JOB).delete()
        s.commit()


def test_each_row_names_its_purpose_its_trigger_and_any_retry(running_job):
    provider = RecordingLLMProvider(_Leaf([_response(), TimeoutError("slow"), _response(), _response()]), record_artifacts=False)

    async def run():
        await provider.call_with_tool(_request("verify_complete_artifact"))
        with pytest.raises(TimeoutError):
            await provider.call_with_tool(_request("repair_rejected_artifact_paths", "4 paths: reassessment.1, safety_alerts.0"))
        await provider.call_with_tool(_request("repair_rejected_artifact_paths", "4 paths: reassessment.1, safety_alerts.0"))
        await provider.call_with_tool(_request("recheck_repaired_artifact_paths", "2 repaired paths"))

    asyncio.run(run())
    with SessionLocal() as s:
        rows = s.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).order_by(PlanGenerationCall.call_index).all()
        reasons = [r.call_reason for r in rows]
    assert len(reasons) == 4 and all(reasons)
    assert reasons[0] == STAGE_PURPOSE["verify_complete_artifact"]
    assert reasons[1].startswith(STAGE_PURPOSE["repair_rejected_artifact_paths"]) and "reassessment.1" in reasons[1]
    assert reasons[2].startswith("technical retry after ") and "reassessment.1" in reasons[2]
    assert reasons[3] == STAGE_PURPOSE["recheck_repaired_artifact_paths"] + " - 2 repaired paths"


def test_every_logical_stage_has_a_stated_purpose():
    from app.features.plan_generation.application.generation_condition import STAGE_OWNER

    assert set(STAGE_OWNER) <= set(STAGE_PURPOSE)


def test_the_reason_is_bounded():
    assert len(call_reason("verify_complete_artifact", _request("verify_complete_artifact", "x" * 1000), None)) == 300
