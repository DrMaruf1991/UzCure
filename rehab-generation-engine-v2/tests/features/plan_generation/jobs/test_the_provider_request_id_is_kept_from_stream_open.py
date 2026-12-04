"""The provider's request id reaches the reserved call row when the stream opens (RC-2).

Offline: the jobs/conftest in-memory ledger, the real recording leaf and the
real ProviderObservation; the "provider" is an in-process fake that opens its
stream the way openai_provider._stream_response does (observation.stream_opened
with the x-request-id) and then never answers. No network.

Before the fix the id was written only by the recorder's finalisation
(call_recorder._finalise), so a process killed mid-stream left a possibly
billed call with no id to reconcile against the vendor, and even a graceful
cancel finalised the row with no observation at all.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.provider_observation import ProviderObservation
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.unit.test_candidate_durable_recovery import request

JOB = "stream-open-job"
REQUEST_ID = "req_0123456789abcdef"


@pytest.fixture(autouse=True)
def _outside_any_run():
    yield
    call_ledger._CONTEXT.set(None)


class OpensThenHangs:
    """A streamed provider call that is accepted and then never answers."""

    def __init__(self) -> None:
        self.opened = asyncio.Event()

    async def call_with_tool(self, req):
        observation = ProviderObservation()
        observation.enter({"max_output_tokens": 4096})
        observation.stream_opened(REQUEST_ID)
        self.opened.set()
        await asyncio.sleep(3600)


def _seed(factory) -> None:
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=JOB,
                doctor_id=7,
                clinic_id=11,
                patient_id=41,
                request_payload={},
                request_hash="h",
                status="running",
                worker_id=get_worker_id(),
                attempt_count=1,
            )
        )
        db.commit()


def _row(factory) -> PlanGenerationCall:
    with factory() as db:
        return db.query(PlanGenerationCall).filter_by(job_id=JOB).one()


async def _wait_for_id(factory) -> dict:
    # One read after the open record had time to land. Polling would not do:
    # the harness shares ONE SQLite connection (StaticPool), so a reader's
    # rollback can undo a write still in flight on another thread.
    await asyncio.sleep(0.5)
    return _row(factory).provider_observation_json or {}


@pytest.mark.asyncio
async def test_the_id_is_on_the_pending_row_while_the_stream_is_open(factory):
    _seed(factory)
    call_ledger.begin(JOB, 1)
    leaf = OpensThenHangs()
    run = asyncio.create_task(RecordingLLMProvider(leaf).call_with_tool(request()))
    await leaf.opened.wait()
    observed = await _wait_for_id(factory)
    # This is all a hard kill would leave: the row is still pending.
    assert _row(factory).outcome == "pending"
    assert observed.get("provider_request_id") == REQUEST_ID
    assert observed.get("provider_request_id_state") == "reported"
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run


@pytest.mark.asyncio
async def test_a_cancelled_call_keeps_the_id_it_opened_with(factory):
    _seed(factory)
    call_ledger.begin(JOB, 1)
    leaf = OpensThenHangs()
    run = asyncio.create_task(RecordingLLMProvider(leaf).call_with_tool(request()))
    await leaf.opened.wait()
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    row = _row(factory)
    assert row.outcome != "pending"
    assert (row.provider_observation_json or {}).get("provider_request_id") == REQUEST_ID
