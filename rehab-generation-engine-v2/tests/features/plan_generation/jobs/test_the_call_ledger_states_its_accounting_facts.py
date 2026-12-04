"""LM-21, OM-44, OM-46, C-C5: the call ledger states which logical call, which tier,
why it was retried, which model went on the wire, and whether its answer was used.

plan_generation_calls kept one row per physical request, but an operator could not
read from it, without decrypting the observation JSON or parsing prose:

* the explicit logical call (1 assess, 2 author, 3 verify with its batches,
  repair and recheck) a physical request belongs to;
* why a request is a retry (only words inside call_reason) - under the
  three-call contract (owner, 2026-10-09) no request is retried, so a refused
  or failed request is the stage's only row;
* the Fast/Standard tier asked for and served (only in the encrypted
  provider_observation_json);
* whether the pipeline used the answer (a refused answer turned into
  rejected_output; a used one looked like every other completed row);
* the model of a request that failed without usage: the row read NULL and the
  usage log "unknown", though the wire reservation named it (R16: failed rows
  lacked model).

Offline: in-memory SQLite (`factory`), the real recording leaf, checkpoint and
recovery provider; the leaf reserves at the wire exactly as the adapter does.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.candidate_checkpoint import SqlCandidateCheckpoint
from app.features.plan_generation.infrastructure.configured_policy import load_configured_policy
from app.features.plan_generation.infrastructure.wire_spend_budget import reserve_wire_budget
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.unit.test_candidate_durable_recovery import no_sleep, request, response

JOB = "ledger-facts-job"
PATIENT, CLINIC, DOCTOR = 44, 13, 9
WIRE_MODEL = "gpt-5.6-terra"
OBSERVED = {
    "version": "provider-observation/1",
    "sdk_status": "returned",
    "requested_service_tier_state": "explicit",
    "requested_service_tier": "fast",
    "returned_service_tier": "priority",
}


@pytest.fixture(autouse=True)
def _ledger_context():
    yield
    call_ledger._CONTEXT.set(None)


@pytest.fixture(autouse=True)
def _no_outage_wait(monkeypatch):
    from app.core import db_retry

    async def instant(_seconds):
        return None

    monkeypatch.setattr(db_retry.asyncio, "sleep", instant)


def _seed(factory) -> None:
    with factory() as db:
        db.add(PlanGenerationJob(
            id=JOB, doctor_id=DOCTOR, clinic_id=CLINIC, patient_id=PATIENT, request_payload={},
            request_hash="h", status="running", worker_id=get_worker_id(), attempt_count=1,
        ))
        db.commit()


class _Wire:
    """Reserves as the adapter does, then answers each value in turn."""

    def __init__(self, *values):
        self.values = list(values)

    async def call_with_tool(self, req):
        await reserve_wire_budget(input_tokens=500, output_tokens=900, cost_usd="0.03", model=WIRE_MODEL)
        value = self.values.pop(0)
        if isinstance(value, BaseException):
            raise value
        return replace(value, provider_observation=OBSERVED)


async def _run(factory, *values, raises=None):
    _seed(factory)
    call_ledger.begin(JOB, 1)
    spend_ledger.begin()
    checkpoint = SqlCandidateCheckpoint(
        subject={"job_id": JOB, "patient_id": PATIENT, "clinic_id": CLINIC, "doctor_id": DOCTOR},
        policy_hash=load_configured_policy().policy_hash(),
        worker_id=get_worker_id(),
    )
    provider = CandidateRecoveryProvider(RecordingLLMProvider(_Wire(*values)), checkpoint, sleep=no_sleep)
    if raises is None:
        answer = await provider.call_with_tool(request())
    else:
        with pytest.raises(raises) as caught:
            await provider.call_with_tool(request())
        answer = caught.value
    with factory() as db:
        rows = db.query(PlanGenerationCall).filter_by(job_id=JOB).order_by(PlanGenerationCall.id).all()
    return answer, rows


async def test_an_answered_call_states_its_logical_call_tier_and_use(factory):
    answer, [row] = await _run(factory, response())
    assert answer.tool_input == response().tool_input
    assert row.outcome == "completed"
    assert row.logical_call == 1, "assess is logical call 1"
    assert (row.requested_service_tier, row.served_service_tier) == ("fast", "priority")
    assert row.result_consumed is True
    assert row.fallback_reason is None


async def test_a_refused_answer_says_so_and_is_the_stages_only_row(factory):
    """Was: a refused answer and its retry say so. Nothing re-buys the refused
    answer: its row says rejected_output, unused, logical call 1, and no second
    row exists."""
    from app.features.plan_generation.domain.errors import ToolCallMissingError

    refused = replace(response(), tool_input={"facts": "not a list"})
    _, rows = await _run(factory, refused, response(), raises=ToolCallMissingError)
    [only] = rows
    assert only.outcome == "rejected_output" and only.result_consumed is False
    assert only.logical_call == 1
    assert only.fallback_reason is None


async def test_a_failed_call_names_the_model_that_went_on_the_wire(factory):
    from app.features.plan_generation.domain.errors import LLMTimeoutError

    _, rows = await _run(factory, TimeoutError("read timeout"), response(), raises=(TimeoutError, LLMTimeoutError))
    [only] = rows
    assert only.outcome == "timeout"
    assert only.model == WIRE_MODEL, "a failed row lost the model its reservation named"
    assert only.result_consumed is None


def test_every_contract_stage_has_its_logical_call():
    from app.features.plan_generation.infrastructure.call_recorder import LOGICAL_CALL, STAGE_PURPOSE

    assert set(LOGICAL_CALL) == set(STAGE_PURPOSE)
    assert sorted(set(LOGICAL_CALL.values())) == [1, 2, 3]
