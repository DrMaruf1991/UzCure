"""OM-16, C4-2: a ledger row that never reached its wire reservation is not unknown spend.

The recording leaf reserves a `pending` row; the OpenAI adapter then reserves the
request's tokens and cost (reserve_wire_budget) and only after that commit sends
it (openai_provider.py). So a leaf-era row (it carries a reservation_token) with
no `budget_reservation` was never on the wire. reserve_wire_budget nevertheless
refused every later request of the job while such a row existed ("Earlier
provider usage is unresolved and unreserved" -> GENERATION_SPEND_CAP_REACHED,
whose doctor-facing text says the budget is exhausted):

* two verification batches run concurrently (pipeline/verification.py,
  asyncio.gather): the second batch reserved while the first sat between its
  row and its reservation, and was refused;
* a claim that died between its row and its reservation left a `pending` row,
  and the re-claim's first request was refused;
* the reservation itself had no outage retry: one connection reset there failed
  the call, left an unreserved row with unknown usage, and every later request
  was refused for it.

A row with no reservation token (written before the wire budget existed) still
fails closed: nothing proves it was not sent.

Real RecordingLLMProvider and reserve_wire_budget over the test database.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy.exc import OperationalError

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.infrastructure import wire_spend_budget
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.wire_spend_budget import (
    GenerationSpendCapReached,
    reserve_wire_budget,
)
from tests.unit.test_g0_call_ledger import _Resp, _req, _rows, _schema  # noqa: F401 (autouse table)
from tests._reference_rows import LEDGER_TEST_CLINIC, LEDGER_TEST_DOCTOR, seed


async def _reserve():
    await reserve_wire_budget(input_tokens=1000, output_tokens=2000, cost_usd="0.02", model="fixture")


class _Wire:
    """Reserves exactly as the adapter does, then answers."""

    def __init__(self):
        self.sent = 0

    async def call_with_tool(self, request):
        await _reserve()
        self.sent += 1
        return _Resp()


@pytest.fixture(autouse=True)
def _no_outage_wait(monkeypatch):
    from app.core import db_retry

    async def instant(_seconds):
        return None

    monkeypatch.setattr(db_retry.asyncio, "sleep", instant)


def test_a_concurrent_batch_between_its_row_and_its_reservation_refuses_nobody():
    job_id = "wire-concurrent-batches"
    a_has_its_row = asyncio.Event()
    b_reserved = asyncio.Event()
    sent: list[str] = []

    class _BatchA:
        async def call_with_tool(self, request):
            a_has_its_row.set()
            await b_reserved.wait()
            await _reserve()
            sent.append("a")
            return _Resp()

    class _BatchB:
        async def call_with_tool(self, request):
            await a_has_its_row.wait()
            try:
                await _reserve()
            finally:
                b_reserved.set()
            sent.append("b")
            return _Resp()

    # Two DIFFERENT calls of the generation: under the three-call contract a
    # second request of the same stage is refused before its body runs, which
    # left batch A waiting forever for B's reservation (stage run 887c800,
    # test_timed_out at 600 s). The subject here is the wire-budget race between
    # two requests in flight, so each names its own stage, and the wait is bounded.
    from dataclasses import replace

    async def both():
        return await asyncio.gather(
            RecordingLLMProvider(_BatchA()).call_with_tool(replace(_req(), generation_stage="assess_patient_context")),
            RecordingLLMProvider(_BatchB()).call_with_tool(
                replace(_req(), generation_stage="author_grounded_rehabilitation_plan")),
            return_exceptions=True,
        )

    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    results = asyncio.run(asyncio.wait_for(both(), 30))
    assert not [r for r in results if isinstance(r, BaseException)], results
    assert sorted(sent) == ["a", "b"]
    assert [r["outcome"] for r in _rows(job_id)] == ["completed", "completed"]


def test_a_reclaim_after_a_death_before_the_reservation_is_not_refused():
    job_id = "wire-died-before-reservation"
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    leaf = RecordingLLMProvider(_Wire())
    ctx = call_ledger.current()
    # The first claim reserved its row and died before the adapter's reservation.
    asyncio.run(leaf._insert_pending(ctx, 0, "assess_patient_context", "sha", _req()))
    assert [r["outcome"] for r in _rows(job_id)] == ["pending"]

    call_ledger.begin(job_id, 2, prior_physical_calls=1)
    wire = _Wire()
    asyncio.run(RecordingLLMProvider(wire).call_with_tool(_req()))
    assert wire.sent == 1


def test_a_connection_reset_during_the_reservation_is_waited_out(monkeypatch):
    job_id = "wire-reservation-outage"
    real = wire_spend_budget.db_in_thread
    attempts: list = []

    async def reset_once(fn):
        attempts.append(fn)
        if len(attempts) == 1:
            raise OperationalError("UPDATE", {}, Exception("connection reset"), connection_invalidated=True)
        return await real(fn)

    monkeypatch.setattr(wire_spend_budget, "db_in_thread", reset_once)
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    wire = _Wire()
    leaf = RecordingLLMProvider(wire)
    # Two different calls of the generation: a second ASSESS is refused by the
    # three-call contract before the reservation this test exercises.
    from dataclasses import replace

    asyncio.run(leaf.call_with_tool(replace(_req(), generation_stage="assess_patient_context")))
    asyncio.run(leaf.call_with_tool(replace(_req(), generation_stage="author_grounded_rehabilitation_plan")))
    assert wire.sent == 2
    assert [r["outcome"] for r in _rows(job_id)] == ["completed", "completed"]


def test_a_lost_commit_acknowledgement_is_not_a_second_dispatch(monkeypatch):
    job_id = "wire-reservation-lost-ack"
    real = wire_spend_budget.db_in_thread
    attempts: list = []

    async def commit_then_reset(fn):
        attempts.append(fn)
        result = await real(fn)
        if len(attempts) == 1:
            raise OperationalError("COMMIT", {}, Exception("connection reset"), connection_invalidated=True)
        return result

    monkeypatch.setattr(wire_spend_budget, "db_in_thread", commit_then_reset)
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    wire = _Wire()
    asyncio.run(RecordingLLMProvider(wire).call_with_tool(_req()))
    assert wire.sent == 1


def test_one_row_still_cannot_reserve_twice():
    job_id = "wire-double-dispatch"

    class _Twice:
        async def call_with_tool(self, request):
            await _reserve()
            await _reserve()
            return _Resp()

    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    with pytest.raises(GenerationSpendCapReached):
        asyncio.run(RecordingLLMProvider(_Twice()).call_with_tool(_req()))


def test_a_row_from_before_the_wire_budget_still_fails_closed():
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall

    job_id = "wire-legacy-unknown"
    with SessionLocal() as db:
        # The legacy row belongs to a job, as every call row does (generation_job_id FK).
        seed(db, jobs=[(job_id, LEDGER_TEST_CLINIC, LEDGER_TEST_DOCTOR)])
        db.add(PlanGenerationCall(
            job_id=job_id, attempt_no=1, stage="assess_patient_context", call_index=0,
            outcome="timeout", reservation_token=None,
        ))
        db.commit()
    spend_ledger.begin()
    call_ledger.begin(job_id, 2, prior_physical_calls=1)
    wire = _Wire()
    # AUTHOR, so the wire budget is what decides: the legacy row already holds
    # ASSESS's one call, which the three-call contract refuses before any budget.
    from dataclasses import replace

    with pytest.raises(GenerationSpendCapReached):
        asyncio.run(RecordingLLMProvider(wire).call_with_tool(
            replace(_req(), generation_stage="author_grounded_rehabilitation_plan")))
    assert wire.sent == 0
