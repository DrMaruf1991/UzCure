"""THE DURABLE FENCE OF THE THREE-CALL CONTRACT (owner, 2026-10-09).

A generation makes exactly three paid calls - ASSESS, AUTHOR, VERIFY - each
once. The recording leaf is where a request becomes a paid call, so it is where
the contract is enforced: under the job's lock, before anything is sent, a
fourth call of any stage is refused, a stage is never bought twice (a failed
call is still a call - there is no retry), and no other stage - a continuation,
a second verification batch, a repair, a recheck, a translation or a check -
is ever reserved for a generation. A new attempt of the same job cannot buy
again what an earlier attempt sent.
"""
import asyncio
from dataclasses import replace

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.dispatch_budget import (
    LogicalCallContractRefused, MAX_PHYSICAL_CALLS_PER_JOB, PhysicalCallCapReached,
)
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from tests.unit.test_g0_call_ledger import _Provider, _req, _rows, _schema  # noqa: F401

A, W, V = "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"
REFUSED = (PhysicalCallCapReached, LogicalCallContractRefused)


def test_the_contract_is_three_named_calls():
    from app.features.plan_generation.application.dispatch_budget import GENERATION_STAGES
    assert GENERATION_STAGES == (A, W, V)
    assert MAX_PHYSICAL_CALLS_PER_JOB == 3


@pytest.mark.parametrize("fourth", [
    A, W, V, "author_gap_continuation", "repair_rejected_artifact_paths",
    "recheck_repaired_artifact_paths", "translate_plan_presentations", "verify_plan_presentations",
])
def test_no_fourth_paid_call_of_any_stage(fourth):
    job = f"three-calls-{fourth[:20]}"
    spend_ledger.begin()
    call_ledger.begin(job, 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    provider = _Provider("ok")
    leaf = RecordingLLMProvider(provider)

    async def run():
        for stage in (A, W, V):
            await leaf.call_with_tool(replace(_req(), generation_stage=stage))
        with pytest.raises(REFUSED):
            await leaf.call_with_tool(replace(_req(), generation_stage=fourth))
        # A later attempt of the same job cannot buy it either.
        call_ledger.begin(job, 2, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
        with pytest.raises(REFUSED):
            await leaf.call_with_tool(replace(_req(), generation_stage=fourth))

    asyncio.run(run())
    assert provider.calls == 3
    assert [row["stage"] for row in _rows(job)] == [A, W, V]


@pytest.mark.parametrize("stage", ["author_gap_continuation", "repair_rejected_artifact_paths",
                                   "translate_plan_presentations", "verify_plan_presentations"])
def test_a_stage_outside_the_three_is_never_reserved_for_a_generation(stage):
    job = f"outside-{stage[:24]}"
    spend_ledger.begin()
    call_ledger.begin(job, 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    provider = _Provider("ok")
    leaf = RecordingLLMProvider(provider)

    async def run():
        await leaf.call_with_tool(replace(_req(), generation_stage=A))
        await leaf.call_with_tool(replace(_req(), generation_stage=W))
        with pytest.raises(REFUSED):
            await leaf.call_with_tool(replace(_req(), generation_stage=stage))

    asyncio.run(run())
    assert provider.calls == 2


def test_a_failed_paid_call_is_never_retried():
    job = "three-calls-no-retry"
    spend_ledger.begin()
    call_ledger.begin(job, 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    failing = RecordingLLMProvider(_Provider("timeout"))

    async def run():
        with pytest.raises(TimeoutError):
            await failing.call_with_tool(replace(_req(), generation_stage=A))
        # Not in this attempt, and not after a wait in the next one.
        with pytest.raises(REFUSED):
            await RecordingLLMProvider(_Provider("ok")).call_with_tool(replace(_req(), generation_stage=A))
        call_ledger.begin(job, 2, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
        with pytest.raises(REFUSED):
            await RecordingLLMProvider(_Provider("ok")).call_with_tool(replace(_req(), generation_stage=A))

    asyncio.run(run())
    assert [row["stage"] for row in _rows(job)] == [A]
