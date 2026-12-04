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
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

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
    create_tables(engine, PlanGenerationJob)
    create_tables(engine, PlanGenerationCall)
    with SessionLocal() as s:
        s.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).delete()
        s.query(PlanGenerationJob).filter(PlanGenerationJob.id == _JOB).delete()
        seed(s, users=[7], patients=[(5, 3)])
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


def test_each_row_names_its_purpose_and_a_failed_call_is_never_retried(running_job):
    """Every physical row states why it was made. Under the three-call contract
    (owner 2026-10-09) the repair/recheck round and technical retries no longer
    exist: a failed call keeps its row and reason, and its re-send is refused
    before dispatch, so the ledger can never show a retry the contract forbids."""
    from app.features.plan_generation.application.dispatch_budget import PhysicalCallCapReached

    provider = RecordingLLMProvider(_Leaf([_response(), _response(), TimeoutError("slow")]), record_artifacts=False)

    async def run():
        await provider.call_with_tool(_request("assess_patient_context"))
        await provider.call_with_tool(_request("author_grounded_rehabilitation_plan"))
        with pytest.raises(TimeoutError):
            await provider.call_with_tool(_request("verify_complete_artifact", "2 claims"))
        with pytest.raises(PhysicalCallCapReached):
            await provider.call_with_tool(_request("verify_complete_artifact", "2 claims"))

    asyncio.run(asyncio.wait_for(run(), 30))
    with SessionLocal() as s:
        rows = s.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).order_by(PlanGenerationCall.call_index).all()
        reasons = [r.call_reason for r in rows]
    assert len(reasons) == 3 and all(reasons)
    assert reasons[0] == STAGE_PURPOSE["assess_patient_context"]
    assert reasons[1] == STAGE_PURPOSE["author_grounded_rehabilitation_plan"]
    assert reasons[2].startswith(STAGE_PURPOSE["verify_complete_artifact"]) and "2 claims" in reasons[2]
    assert not any(r.startswith("technical retry") for r in reasons)


def test_every_logical_stage_has_a_stated_purpose():
    from app.features.plan_generation.application.generation_condition import (
        RETIRED_GAP_CONTINUATION_STAGE,
        STAGE_OWNER,
    )

    # The retired gap continuation is only READ from old rows; nothing can
    # reserve it, so no new row needs its purpose (N1).
    assert set(STAGE_OWNER) - {RETIRED_GAP_CONTINUATION_STAGE} <= set(STAGE_PURPOSE)
    assert RETIRED_GAP_CONTINUATION_STAGE not in STAGE_PURPOSE


def test_the_reason_is_bounded():
    assert len(call_reason("verify_complete_artifact", _request("verify_complete_artifact", "x" * 1000), None)) == 300
