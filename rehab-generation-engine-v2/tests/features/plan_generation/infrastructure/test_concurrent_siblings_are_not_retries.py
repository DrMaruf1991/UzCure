"""S2: a technical retry is a re-send of the SAME request, never a concurrent sibling.

LIVE preview measurement (2026-10-08, read-only, plan_generation_calls, 376 rows,
25 jobs of 2026-10-07): 240 rows carried ``fallback_reason='pending'`` and a
``call_reason`` beginning "technical retry after pending". 239 of them started
while a same-stage sibling of the same job was still in flight (the chunked
presentation fan-out and the size-split Call 3 batches start within ~70 ms of
each other), and 0 of 240 re-sent a request whose ``prompt_sha`` had been sent
before. The ledger therefore reported 240 retries where there were none, and the
retry count the owner requires (S2) could not be read from it.

Earliest bad state: ``RecordingLLMProvider._insert_pending`` labels a request as
a retry when the most recent row of the same STAGE is not ``completed``, whatever
request that row carried and even when it is merely ``pending`` (in flight).

Invariant: a row is a technical retry only when an earlier row of the same job
and stage carried the identical request (same ``prompt_sha``); its
``fallback_reason`` names that earlier request's outcome or error class.
"""

from __future__ import annotations

import asyncio

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.ports import LLMRequest, LLMResponse
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_JOB = "concurrent-sibling-job"


def _response():
    return LLMResponse(tool_input={"ok": True}, raw_text="", input_tokens=10, output_tokens=5,
                       cache_read_tokens=0, cache_creation_tokens=0, latency_ms=1, estimated_cost_usd=0.0,
                       model="stub-model")


def _request(stage: str, chunk: str) -> LLMRequest:
    # Distinct user messages: distinct requests (distinct prompt_sha), as two
    # presentation chunks or two size-split verification batches are.
    return LLMRequest(system=[], user_message=chunk, tool_schema={}, tool_name="t",
                      generation_stage=stage, call_reason="derived_plan_presentation")


class _FanOutLeaf:
    """Every sibling stays in flight (its row pending) until all have been reserved.

    Earlier, different-stage requests pass straight through.
    """

    def __init__(self, stage: str, siblings: int):
        self.stage = stage
        self.siblings = siblings
        self.entered: list[asyncio.Event] = []
        self.release = asyncio.Event()

    async def call_with_tool(self, request):
        if request.generation_stage != self.stage:
            return _response()
        event = asyncio.Event()
        self.entered.append(event)
        event.set()
        if len(self.entered) == self.siblings:
            self.release.set()
        await self.release.wait()
        return _response()


class _FailThenAnswer:
    def __init__(self):
        self.calls = 0

    async def call_with_tool(self, request):
        self.calls += 1
        if self.calls == 1:
            raise TimeoutError("slow")
        return _response()


@pytest.fixture
def running_job():
    create_tables(engine, PlanGenerationJob)
    create_tables(engine, PlanGenerationCall)
    with SessionLocal() as s:
        s.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).delete()
        s.query(PlanGenerationJob).filter(PlanGenerationJob.id == _JOB).delete()
        seed(s, users=[7], patients=[(5, 3)])
        s.add(PlanGenerationJob(id=_JOB, doctor_id=7, clinic_id=3, patient_id=5, request_payload={},
                                request_hash="concurrent-sibling", status="running",
                                worker_id=get_worker_id(), attempt_count=1))
        s.commit()
    yield
    call_ledger._CONTEXT.set(None)
    with SessionLocal() as s:
        s.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).delete()
        s.query(PlanGenerationJob).filter(PlanGenerationJob.id == _JOB).delete()
        s.commit()


def _rows():
    with SessionLocal() as s:
        return [
            (r.stage, r.outcome, r.fallback_reason, r.call_reason)
            for r in s.query(PlanGenerationCall)
            .filter(PlanGenerationCall.job_id == _JOB)
            .order_by(PlanGenerationCall.id)
            .all()
        ]


class _PassThrough:
    """Answers every request after a short time in flight, so concurrent siblings overlap."""

    def __init__(self):
        self.entered: list[str] = []

    async def call_with_tool(self, request):
        self.entered.append(request.generation_stage)
        await asyncio.sleep(0.05)
        return _response()


async def _prior(provider, stages):
    call_ledger.begin(_JOB, 1)
    for stage, message in stages:
        await provider.call_with_tool(LLMRequest(system=[], user_message=message, tool_schema={},
                                                 tool_name="t", generation_stage=stage))


# THE THREE-CALL CONTRACT (owner, 2026-10-09). The chunked presentation fan-out
# and the size-split Call 3 batches this module measured no longer exist inside
# a generation. The earlier test waited, unbounded, for each translation sibling
# to reach the provider; the contract refuses them before dispatch, so the wait
# never ended and the full suite timed out (gate full-38895a2-01, 600 s). The
# invariant is kept where siblings can still meet - a refused or capped request
# is never recorded as a technical retry - and every wait is bounded.
_THREE = (("assess_patient_context", "assess"), ("author_grounded_rehabilitation_plan", "author"))


def test_a_presentation_call_inside_a_generation_is_refused_before_dispatch(running_job):
    from app.features.plan_generation.application.dispatch_budget import LogicalCallContractRefused

    leaf = _PassThrough()
    provider = RecordingLLMProvider(leaf, record_artifacts=False)

    async def run():
        await _prior(provider, (*_THREE, ("verify_complete_artifact", "verify")))
        with pytest.raises(LogicalCallContractRefused):
            await provider.call_with_tool(_request("translate_plan_presentations", "chunk 0"))

    asyncio.run(asyncio.wait_for(run(), 30))
    assert "translate_plan_presentations" not in leaf.entered
    assert [r for r in _rows() if r[0] == "translate_plan_presentations"] == []


def test_a_concurrent_verify_beyond_three_calls_is_refused_never_labelled_a_retry(running_job):
    from app.features.plan_generation.application.dispatch_budget import (
        LogicalCallContractRefused, PhysicalCallCapReached,
    )

    leaf = _PassThrough()
    provider = RecordingLLMProvider(leaf, record_artifacts=False)

    async def run():
        await _prior(provider, _THREE)
        return await asyncio.gather(
            *(provider.call_with_tool(_request("verify_complete_artifact", f"batch {i}")) for i in range(2)),
            return_exceptions=True,
        )

    results = asyncio.run(asyncio.wait_for(run(), 30))
    refused = [r for r in results if isinstance(r, BaseException)]
    assert len(refused) == 1, results
    assert isinstance(refused[0], (PhysicalCallCapReached, LogicalCallContractRefused)), repr(refused[0])
    assert leaf.entered.count("verify_complete_artifact") == 1
    rows = [r for r in _rows() if r[0] == "verify_complete_artifact"]
    assert [r[1] for r in rows].count("completed") == 1
    mislabelled = [r for r in rows if r[2] is not None or (r[3] or "").startswith("technical retry")]
    assert mislabelled == [], f"a refused concurrent request was recorded as a technical retry: {mislabelled}"


# NO RETRIES (owner, 2026-10-09: exactly three paid calls, no retries). A stage
# that has made its one call - completed or failed - is never dispatched again in
# the generation: the re-send is refused before the wire and records no row, so
# the ledger can never report a retry that the contract forbids. A failed call
# ends the job honestly (draft or hold); it is not repeated.


@pytest.mark.parametrize("second_message", ["assess", "assess part B"])
def test_a_resend_after_a_failed_call_is_refused_never_dispatched(running_job, second_message):
    from app.features.plan_generation.application.dispatch_budget import PhysicalCallCapReached

    leaf = _FailThenAnswer()
    provider = RecordingLLMProvider(leaf, record_artifacts=False)

    async def run():
        call_ledger.begin(_JOB, 1)
        with pytest.raises(TimeoutError):
            await provider.call_with_tool(LLMRequest(system=[], user_message="assess", tool_schema={},
                                                     tool_name="t", generation_stage="assess_patient_context"))
        with pytest.raises(PhysicalCallCapReached):
            await provider.call_with_tool(LLMRequest(system=[], user_message=second_message, tool_schema={},
                                                     tool_name="t", generation_stage="assess_patient_context"))

    asyncio.run(asyncio.wait_for(run(), 30))
    assert leaf.calls == 1
    [only] = _rows()
    assert only[1] == "timeout" and only[2] is None


# MEASURED 2026-10-11 (combined release, full features run under load): the test
# above admitted BOTH concurrent verify requests (0 refused). On SQLite, FOR UPDATE
# is dropped, so claim_is_current(exclusive=True) serialised nothing: two
# reservations could each count zero verify rows before either inserted. Postgres
# (staging) serialises on the job row; the test database did not, so the gate was
# timing-dependent. This test removes the timing: every reservation pauses between
# its count and its insert, so only a lock taken BEFORE the count can refuse the
# second one.
def test_a_job_reservation_counts_and_inserts_under_one_writer_lock(running_job, monkeypatch):
    import time as _time

    from app.features.plan_generation.application.dispatch_budget import (
        LogicalCallContractRefused, PhysicalCallCapReached,
    )
    from app.features.plan_generation.infrastructure import call_recorder

    original = call_recorder._assert_three_call_contract

    def counted_then_paused(*args, **kwargs):
        original(*args, **kwargs)
        _time.sleep(0.3)

    monkeypatch.setattr(call_recorder, "_assert_three_call_contract", counted_then_paused)
    leaf = _PassThrough()
    provider = RecordingLLMProvider(leaf, record_artifacts=False)

    async def run():
        await _prior(provider, _THREE)
        return await asyncio.gather(
            *(provider.call_with_tool(_request("verify_complete_artifact", f"batch {i}")) for i in range(2)),
            return_exceptions=True,
        )

    results = asyncio.run(asyncio.wait_for(run(), 30))
    refused = [r for r in results if isinstance(r, BaseException)]
    assert len(refused) == 1, results
    assert isinstance(refused[0], (PhysicalCallCapReached, LogicalCallContractRefused)), repr(refused[0])
    assert leaf.entered.count("verify_complete_artifact") == 1
