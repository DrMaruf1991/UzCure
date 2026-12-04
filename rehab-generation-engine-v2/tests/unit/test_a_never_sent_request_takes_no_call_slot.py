"""C4-3: a request refused before the wire does not spend one of the job's three calls.

(Written when the cap was five; the three-call contract, owner 2026-10-09, keeps
the rule: a refused, never-sent row takes neither its stage nor a slot.)

The recording leaf reserves a ledger row before the adapter runs. The adapter can
still refuse locally, before anything leaves the process: the measured input does
not fit (`context_overflow`) or the wire spend reservation refuses
(`budget_refused`). The row is kept as the record of that refusal, with zero usage,
and every usage reader already says it was no request (durable_usage,
usage_reconciliation, generation_condition). The physical-call cap did not: the
leaf's in-memory count (`next_index`), its durable count under the job lock
(call_recorder._insert_pending) and the worker's count for a re-claim
(worker._prior_physical_calls) counted every row, so a refused, never-sent row
took one of the job's five requests and the fifth real request was refused with
PHYSICAL_CALL_CAP_REACHED.

Real RecordingLLMProvider over the test database; the stub refuses the way the
OpenAI adapter does (openai_provider.py: ContextOverflowError before the SDK,
GenerationSpendCapReached from reserve_wire_budget), then answers.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from dataclasses import replace

from app.features.plan_generation.application.dispatch_budget import GENERATION_STAGES, MAX_PHYSICAL_CALLS_PER_JOB
from app.features.plan_generation.domain.errors import ContextOverflowError
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.wire_spend_budget import GenerationSpendCapReached
from tests.unit.test_g0_call_ledger import _Resp, _req, _rows, _schema  # noqa: F401 (autouse table)


class _RefusesFirst:
    def __init__(self, refusal: BaseException):
        self.refusal = refusal
        self.sent = 0
        self.asked = 0

    async def call_with_tool(self, request):
        self.asked += 1
        if self.asked == 1:
            raise self.refusal
        self.sent += 1
        return _Resp()


def _stage(stage):
    return replace(_req(), generation_stage=stage)


ASSESS = GENERATION_STAGES[0]


REFUSALS = {
    "context_overflow": lambda: ContextOverflowError("measured input exceeds the window"),
    "budget_refused": lambda: GenerationSpendCapReached("Physical reservation is not current"),
}


@pytest.mark.parametrize("outcome", sorted(REFUSALS))
def test_a_refused_row_leaves_all_three_calls_to_the_job(outcome):
    job_id = f"never-sent-{outcome}"
    inner = _RefusesFirst(REFUSALS[outcome]())
    provider = RecordingLLMProvider(inner)
    spend_ledger.begin()
    call_ledger.begin(job_id, 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    with pytest.raises(Exception):
        asyncio.run(provider.call_with_tool(_stage(ASSESS)))
    for stage in GENERATION_STAGES:  # ASSESS too: the refused row did not consume it
        asyncio.run(provider.call_with_tool(_stage(stage)))
    assert inner.sent == MAX_PHYSICAL_CALLS_PER_JOB
    rows = _rows(job_id)
    assert [r["outcome"] for r in rows] == [outcome] + ["completed"] * MAX_PHYSICAL_CALLS_PER_JOB


@pytest.mark.parametrize("outcome", sorted(REFUSALS))
def test_a_reclaimed_job_does_not_count_its_refused_row(outcome):
    from app.db.database import SessionLocal
    from app.features.plan_generation.jobs.worker import _prior_physical_calls

    job_id = f"never-sent-reclaim-{outcome}"
    inner = _RefusesFirst(REFUSALS[outcome]())
    provider = RecordingLLMProvider(inner)
    spend_ledger.begin()
    call_ledger.begin(job_id, 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    with pytest.raises(Exception):
        asyncio.run(provider.call_with_tool(_stage(ASSESS)))
    asyncio.run(provider.call_with_tool(_stage(ASSESS)))
    with SessionLocal() as db:
        prior = asyncio.run(_prior_physical_calls(db, job_id))
    assert prior == 1, "the refused row counted as a request the vendor received"
    call_ledger.begin(
        job_id, 2, prior_physical_calls=prior, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB
    )
    for stage in GENERATION_STAGES[1:]:
        asyncio.run(provider.call_with_tool(_stage(stage)))
    assert inner.sent == MAX_PHYSICAL_CALLS_PER_JOB


def test_the_fourth_real_request_is_still_refused():
    from app.features.plan_generation.application.dispatch_budget import PhysicalCallCapReached

    job_id = "never-sent-cap-holds"
    inner = _RefusesFirst(REFUSALS["budget_refused"]())
    provider = RecordingLLMProvider(inner)
    spend_ledger.begin()
    call_ledger.begin(job_id, 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    with pytest.raises(GenerationSpendCapReached):
        asyncio.run(provider.call_with_tool(_stage(ASSESS)))
    for stage in GENERATION_STAGES:
        asyncio.run(provider.call_with_tool(_stage(stage)))
    with pytest.raises(PhysicalCallCapReached):
        asyncio.run(provider.call_with_tool(_stage(ASSESS)))
    assert inner.sent == MAX_PHYSICAL_CALLS_PER_JOB


def test_one_definition_of_a_never_sent_row():
    from app.features.plan_generation.application.call_ledger import NEVER_SENT_OUTCOMES

    # claim_lost: refused because the claim stopped being current, before the wire
    # (test_a_claim_lost_before_the_wire_is_never_sent).
    assert NEVER_SENT_OUTCOMES == frozenset({"context_overflow", "budget_refused", "claim_lost"})
