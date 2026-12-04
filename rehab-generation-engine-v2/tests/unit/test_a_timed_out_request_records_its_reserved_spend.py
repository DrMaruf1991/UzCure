"""OM-3, R1-04 (decided): a request that timed out after dispatch is spend, recorded as its reserved
estimate and labelled estimated -- never NULL, never presented as measured.

The wire budget reserves each physical request's tokens and cost before it is sent
(wire_spend_budget.reserve_wire_budget). A timeout carries no usage, so the call row and the job's
spend ledger recorded NULL tokens and cost: the job's spend under-counted billed work. Real
RecordingLLMProvider over the test database; the stub reserves exactly as the adapter does, then times out.
"""
import asyncio

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from tests.unit.test_g0_call_ledger import _req, _Resp, _schema  # noqa: F401 (_schema: autouse table + claim)


class _ReservesThenTimesOut:
    def __init__(self, usage=None):
        self.usage = usage

    async def call_with_tool(self, request):
        from app.features.plan_generation.infrastructure.wire_spend_budget import reserve_wire_budget

        await reserve_wire_budget(input_tokens=1000, output_tokens=2000, cost_usd="0.02", model="fixture")
        error = TimeoutError("read timeout after dispatch")
        if self.usage is not None:
            error.usage = self.usage
        raise error


def _row(job_id):
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall

    with SessionLocal() as db:
        return db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == job_id).one()


def _run(job_id, stub):
    call_ledger.begin(job_id, 1)
    spend_ledger.begin()
    with pytest.raises(Exception) as caught:
        asyncio.run(RecordingLLMProvider(stub).call_with_tool(_req()))
    return caught.value


def test_the_timed_out_call_carries_its_reserved_estimate_labelled():
    job_id = "om3-timeout-estimate"
    error = _run(job_id, _ReservesThenTimesOut())
    assert getattr(error, "code", "") == "LLM_TIMEOUT"
    row = _row(job_id)
    assert row.outcome == "timeout"
    assert (row.input_tokens, row.output_tokens, float(row.estimated_cost_usd)) == (1000, 2000, 0.02)
    assert row.provider_observation_json["usage_basis"] == "reserved_estimate"


def test_the_jobs_spend_counts_it_and_says_it_is_estimated():
    _run("om3-timeout-spend", _ReservesThenTimesOut())
    totals = spend_ledger.totals()
    assert totals["estimated_cost_usd"] == pytest.approx(0.02)
    assert totals["unknown_usage_calls"] == 0 and totals["cost_is_partial"] is False
    assert totals["estimated_usage_calls"] == 1


def test_usage_the_provider_reported_stays_measured():
    job_id = "om3-timeout-measured"
    _run(job_id, _ReservesThenTimesOut(usage={"input_tokens": 700, "output_tokens": 10, "estimated_cost_usd": 0.005}))
    row = _row(job_id)
    assert (row.input_tokens, row.output_tokens) == (700, 10)
    assert row.provider_observation_json["usage_basis"] == "provider_reported"
    assert float(row.estimated_cost_usd) == pytest.approx(0.005)
    assert float(row.provider_observation_json["budget_reservation"]["cost_usd"]) == pytest.approx(0.02)
    assert spend_ledger.totals()["estimated_usage_calls"] == 0
