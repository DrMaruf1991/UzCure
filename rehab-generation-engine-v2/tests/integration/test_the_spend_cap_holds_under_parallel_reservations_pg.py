"""PART T: the per-generation dollar cap stops spend when calls reserve in parallel.

`reserve_wire_budget` (wire_spend_budget.py) is the only place a priced request
is admitted to the provider wire. The localization stage starts up to 18 flows
at once (plan_presentations.py, asyncio.gather), and the Verify batches run in
parallel, so the cap is only real if parallel reservations cannot all read the
same "spent so far" and all pass. The serializer is the exclusive job-row lock
taken by `claim_is_current(..., exclusive=True)`.

The offline unit tests (tests/unit/test_generation_wire_spend_budget.py) patch
`claim_is_current` to `True`, and SQLite ignores FOR UPDATE, so no test ever ran
parallel reservations against the real lock. This one does, on PostgreSQL, with
no provider: 18 concurrent reservations of $0.40 under the default $5 cap.

Invariant: the sum of admitted reservations never exceeds the cap, and exactly
the reservations that fit are admitted (12 x $0.40 = $4.80; the 13th would be
$5.20). A refused reservation never reaches the wire (it raises before the
adapter's send).
"""

from __future__ import annotations

import asyncio
import os
from decimal import Decimal

import pytest

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in TEST_URL,
        reason="row locks are the serializer under test; set TEST_DATABASE_URL to PostgreSQL",
    ),
]

JOB = "spend-cap-parallel-000000000000001"
PARALLEL = 18  # plan_presentations.py: 6 chunks x 3 locales started together
EACH = Decimal("0.40")


@pytest.fixture
def pending_rows(monkeypatch):
    from app.db.database import SessionLocal
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.jobs.identity import get_worker_id
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_job import PlanGenerationJob
    from tests._reference_rows import LEDGER_TEST_CLINIC, LEDGER_TEST_DOCTOR, seed

    monkeypatch.delenv("PLAN_GENERATION_MAX_COST_USD", raising=False)  # the shipped default, $5
    monkeypatch.delenv("PLAN_GENERATION_MAX_INPUT_TOKENS", raising=False)
    monkeypatch.delenv("PLAN_GENERATION_MAX_OUTPUT_TOKENS", raising=False)
    with SessionLocal() as db:
        seed(db, jobs=[(JOB, LEDGER_TEST_CLINIC, LEDGER_TEST_DOCTOR)])
        db.query(PlanGenerationJob).filter(PlanGenerationJob.id == JOB).update(
            {"worker_id": get_worker_id(), "status": "running", "attempt_count": 1},
            synchronize_session=False,
        )
        ids = []
        for index in range(PARALLEL):
            row = PlanGenerationCall(
                job_id=JOB, attempt_no=1, call_index=index,
                stage="translate_plan_presentations", provider="openai", model="fixture",
                outcome="pending", reservation_token=f"tok-{index}",
            )
            db.add(row)
            db.flush()
            ids.append(row.id)
        db.commit()
    call_ledger.begin(JOB, 1)
    try:
        yield ids
    finally:
        call_ledger._CONTEXT.set(None)
        with SessionLocal() as db:
            db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == JOB).delete(
                synchronize_session=False
            )
            db.query(PlanGenerationJob).filter(PlanGenerationJob.id == JOB).delete(
                synchronize_session=False
            )
            db.commit()


async def _reserve_all(ids):
    from app.features.plan_generation.application import spend_ledger
    from app.features.plan_generation.infrastructure.wire_spend_budget import (
        GenerationSpendCapReached,
        reserve_wire_budget,
    )

    start = asyncio.Event()

    async def one(row_id):
        spend_ledger._PHYSICAL_CALL_ID.set(row_id)  # task-local, as the recording leaf sets it
        await start.wait()
        try:
            await reserve_wire_budget(
                input_tokens=1000, output_tokens=2000, cost_usd=str(EACH), model="fixture"
            )
            return "admitted"
        except GenerationSpendCapReached:
            return "refused"

    tasks = [asyncio.create_task(one(i)) for i in ids]
    await asyncio.sleep(0)
    start.set()
    return await asyncio.gather(*tasks)


def _reserved_total() -> Decimal:
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall

    with SessionLocal() as db:
        total = Decimal(0)
        for row in db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == JOB):
            reservation = (row.provider_observation_json or {}).get("budget_reservation")
            if reservation:
                total += Decimal(reservation["cost_usd"])
        return total


@pytest.mark.asyncio
async def test_parallel_reservations_never_exceed_the_five_dollar_cap(pending_rows):
    outcomes = await _reserve_all(pending_rows)
    admitted = outcomes.count("admitted")
    assert _reserved_total() <= Decimal("5"), outcomes
    assert admitted == 12, outcomes  # 12 x $0.40 = $4.80 fits; a 13th would be $5.20
    assert outcomes.count("refused") == PARALLEL - 12
