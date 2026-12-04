"""C4-4, B-17: a possibly billed request is priced by what went on the wire.

Before a request leaves the process the adapter reserves its tokens and cost at
the final wire shape and the service tier it asked for (openai_provider.py ->
reserve_wire_budget). That reservation is the one durable price of the request.
Two places priced possibly billed work without it:

* the recording leaf filled a request's unknown usage from its reservation only
  for a TIMEOUT (OM-3); a request whose stream the provider opened and that then
  broke kept NULL usage and NULL cost (B-17: "aborted streams");
* the abandonment record (unresolved_dispatch._possible_cost) priced an
  unanswered request from the row's `model`, which an unanswered row does not
  carry (possible cost: unknown), and where it did, at Standard rates whatever
  tier was requested (C4-4: "abandonment prices rows null/Standard").

Offline: in-memory SQLite (`factory`), the real recording leaf, checkpoint,
recovery provider, admission and unresolved-dispatch code; the in-process leaf
reserves exactly as the adapter does.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.openai_provider import _estimate_cost
from app.features.plan_generation.infrastructure.wire_spend_budget import reserve_wire_budget
from app.models.plan_generation_event import PlanGenerationEvent
from tests.features.plan_generation.jobs.test_an_interrupted_call_never_blocks_the_patient import (  # noqa: F401
    CLINIC,
    DOCTOR,
    JOB,
    LONG_AGO,
    _outside_any_run,
    calls,
    checkpoint,
    generate,
    ledger,
    seed,
    started,
)
from tests.unit.test_candidate_durable_recovery import no_sleep, request
from tests.support import reached

MODEL = "gpt-5.6-terra"
IN, OUT = 4000, 8000
FAST_COST = str(_estimate_cost(MODEL, IN, OUT, 0, service_tier="fast"))
STANDARD_COST = float(_estimate_cost(MODEL, IN, OUT, 0))


class _ReservesFastThenBlocks:
    """The adapter's order: reserve at the requested (Fast) tier, then the wire."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()

    async def call_with_tool(self, req):
        await reserve_wire_budget(input_tokens=IN, output_tokens=OUT, cost_usd=FAST_COST, model=MODEL)
        self.entered.set()
        await asyncio.sleep(3600)


async def _cancelled_in_flight(factory) -> None:
    seed(factory)
    call_ledger.begin(JOB, 1)
    spend_ledger.begin()
    leaf = _ReservesFastThenBlocks()
    run = asyncio.create_task(
        CandidateRecoveryProvider(RecordingLLMProvider(leaf), checkpoint(), sleep=no_sleep)
        .call_with_tool(request())
    )
    await reached(leaf.entered, run)
    with factory() as db:
        assert await SqlJobRepo(db).cancel(job_id=JOB, doctor_id=DOCTOR, clinic_id=CLINIC)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    call_ledger._CONTEXT.set(None)


async def test_a_request_cancelled_before_any_stream_keeps_unknown_usage(ledger):
    """Control (OM-3's scope, pinned by test_provider_observation): no stream, no spend claimed."""
    await _cancelled_in_flight(ledger)
    [row] = calls(ledger)
    assert row.outcome == "cancelled"
    assert row.input_tokens is None and row.estimated_cost_usd is None


async def test_the_abandoned_request_is_priced_at_the_tier_it_was_sent(ledger):
    await _cancelled_in_flight(ledger)
    # The row named its model and no measured cost: the old pricing path ran
    # at Standard rates, half the Fast request's price.
    started(ledger, LONG_AGO, model=MODEL, provider="openai")
    admitted = await generate(ledger, key="after-the-deadline")
    assert not isinstance(admitted, Exception), admitted
    with ledger() as db:
        meta = db.query(PlanGenerationEvent).filter_by(
            job_id=JOB, event_type="dispatch_abandoned"
        ).one().meta
    [abandoned] = meta["calls"]
    assert abandoned["possible_cost_usd"] == pytest.approx(float(FAST_COST))
    assert abandoned["possible_cost_usd"] != pytest.approx(STANDARD_COST)
    assert abandoned["cost_basis"] == "wire_reservation"
    assert meta["possible_cost_usd"] == pytest.approx(float(FAST_COST))


async def test_an_unanswered_row_without_a_model_is_still_priced(ledger):
    await _cancelled_in_flight(ledger)
    started(ledger, LONG_AGO, model=None, input_tokens=None, output_tokens=None,
            estimated_cost_usd=None, outcome="pending")
    admitted = await generate(ledger, key="after-a-killed-process")
    assert not isinstance(admitted, Exception), admitted
    with ledger() as db:
        meta = db.query(PlanGenerationEvent).filter_by(
            job_id=JOB, event_type="dispatch_abandoned"
        ).one().meta
    assert meta["possible_cost_usd"] == pytest.approx(float(FAST_COST)), meta


def _finalised(job_id: str, error: BaseException, observation: dict | None):
    from tests.unit.test_g0_call_ledger import _req

    class _ReservesThenFails:
        async def call_with_tool(self, request):
            await reserve_wire_budget(input_tokens=IN, output_tokens=OUT, cost_usd=FAST_COST, model=MODEL)
            if observation is not None:
                error.provider_observation = observation
            raise error

    call_ledger.begin(job_id, 1)
    spend_ledger.begin()
    with pytest.raises(type(error)):
        asyncio.run(RecordingLLMProvider(_ReservesThenFails()).call_with_tool(_req()))
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall

    with SessionLocal() as db:
        return db.query(PlanGenerationCall).filter_by(job_id=job_id).one()


_OPENED = {"version": "provider-observation/1", "sdk_status": "raised", "stream_end": "none"}
_REFUSED = {"version": "provider-observation/1", "sdk_status": "raised"}


def test_a_stream_that_opened_then_broke_carries_its_reserved_spend(sqlite_call_table):
    row = _finalised("b17-stream-broke", ConnectionResetError("stream reset"), _OPENED)
    assert row.outcome == "provider_error"
    assert (row.input_tokens, row.output_tokens) == (IN, OUT)
    assert row.provider_observation_json["usage_basis"] == "reserved_estimate"


def test_a_request_refused_before_its_stream_keeps_unknown_usage(sqlite_call_table):
    """Control: a status refusal before any stream is not presented as spend."""
    row = _finalised("b17-refused-before-stream", ConnectionRefusedError("503"), _REFUSED)
    assert row.outcome == "provider_error"
    assert row.input_tokens is None and row.estimated_cost_usd is None


@pytest.fixture
def sqlite_call_table(factory, monkeypatch):
    """The in-memory call ledger; these two tests are about pricing, not the fence."""
    from app.features.plan_generation.infrastructure import job_repo

    monkeypatch.setattr(job_repo, "claim_is_current", lambda db, **kw: True)
    yield
    call_ledger._CONTEXT.set(None)


def test_provider_reported_usage_is_distinct_from_reserved_budget(sqlite_call_table):
    from types import SimpleNamespace
    from tests.unit.test_g0_call_ledger import _req
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall

    class Completed:
        async def call_with_tool(self, request):
            await reserve_wire_budget(input_tokens=IN, output_tokens=OUT, cost_usd=FAST_COST, model=MODEL)
            return SimpleNamespace(input_tokens=100, output_tokens=20, estimated_cost_usd=.001,
                                   model=MODEL, tool_input={})

    call_ledger.begin("reported-versus-reserved", 1)
    spend_ledger.begin()
    asyncio.run(RecordingLLMProvider(Completed(), provider_name="openai").call_with_tool(_req()))
    with SessionLocal() as db:
        row = db.query(PlanGenerationCall).filter_by(job_id="reported-versus-reserved").one()
        assert row.provider_observation_json["usage_basis"] == "provider_reported"
        assert row.input_tokens == 100 and row.output_tokens == 20
        assert float(row.estimated_cost_usd) == .001
