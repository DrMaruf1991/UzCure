"""RC-11 / A-CALL-2 under the three-call contract: verification is ONE call.

Was: one call when the claims fit; on overflow, even concurrent batches. EXACTLY
ONE VERIFICATION CALL (owner, 2026-10-09): every claim is judged in one request,
whatever MAX_VERIFY_BATCH says, and a plan whose judgements cannot fit one
answer stops BEFORE any dispatch as an honest typed draft (context_capacity,
DOCTOR_DRAFT, no delivered clinical content) - never a verified prefix, never a
silently truncated claim set, never content presented as verified that VERIFY
did not judge. A failed call is recorded exactly once.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace as dataclass_replace

import pytest

from app.features.plan_generation.application.candidate_budget import CaseSignal
from app.features.plan_generation.application.candidate_pipeline import (
    MAX_VERIFY_BATCH,
    CandidatePipeline,
    LayerCallFailed,
    StageCall,
)
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
from app.features.plan_generation.domain.errors import ToolCallMissingError
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.unit.test_candidate_durable_recovery import no_sleep, response
from tests.unit.test_candidate_verification_capacity import CapacityProvider


class ConcurrencyProvider(CapacityProvider):
    def __init__(self):
        super().__init__()
        self.in_flight = 0
        self.peak = 0

    async def call_with_tool(self, request):
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            await asyncio.sleep(0.01)
            return await super().call_with_tool(request)
        finally:
            self.in_flight -= 1


def _claims(count):
    return [
        {
            "claim_path": f"reassessment.{index}",
            "text": f"Distinct statement {index}",
            "provenance": {"grounding_source": "patient_context"},
        }
        for index in range(count)
    ]


def _pipeline(llm):
    return CandidatePipeline(
        llm=llm,
        evidence_retriever=None,
        exercise_repo=None,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
    )


async def _verify(count):
    provider = ConcurrencyProvider()
    claims = _claims(count)
    verdicts, calls = await _pipeline(CandidateRecoveryProvider(provider, sleep=no_sleep))._verify(
        statements=claims,
        assessment={},
        pack=[],
        target_language="en",
        signal=CaseSignal(claim_count=count),
    )
    assert {row["claim_path"] for row in verdicts} == {row["claim_path"] for row in claims}
    return provider, calls


@pytest.mark.asyncio
async def test_claims_that_fit_one_call_are_verified_in_one_call():
    provider, calls = await _verify(MAX_VERIFY_BATCH)
    assert len(provider.requests) == 1 and len(calls) == 1


@pytest.mark.asyncio
async def test_claims_past_the_old_batch_size_are_still_one_call():
    """Was: an overflow splits evenly and runs the batches together (85 + 85)."""
    provider, calls = await _verify(MAX_VERIFY_BATCH + 50)
    [only] = provider.requests
    assert len(json.loads(only.user_message)["claims"]) == MAX_VERIFY_BATCH + 50
    assert provider.peak == 1
    assert [call.physical_index for call in calls] == [0]


@pytest.mark.asyncio
async def test_a_failed_verification_call_is_recorded_once_and_nothing_else_is_bought():
    """Was: a failed batch does not discard the answers already paid for. There
    is one call: its failure is the layer's typed failure, carrying the billed
    call, and no sibling or retry exists."""

    class Fails(ConcurrencyProvider):
        async def call_with_tool(self, request):
            self.requests.append(request)
            raise ToolCallMissingError("injected")

    provider = Fails()
    with pytest.raises(LayerCallFailed) as raised:
        await _pipeline(provider)._verify(
            statements=_claims(MAX_VERIFY_BATCH + 50),
            assessment={},
            pack=[],
            target_language="en",
            signal=CaseSignal(claim_count=MAX_VERIFY_BATCH + 50),
        )
    assert len(provider.requests) == 1
    assert raised.value.completed_calls == []
    assert isinstance(raised.value.failed_call, StageCall)


@pytest.mark.asyncio
async def test_run_level_overflow_refuses_complete_artifact_before_prefix_dispatch(monkeypatch):
    """An oversized artifact receives no paid prefix and no actionable remainder."""
    from tests.bench import candidate_hooks
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 400)

    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = await pipeline.run(
        case_text=(
            "68-year-old woman, five days after right total knee arthroplasty. "
            "Range of motion 0-70 degrees, pain 4/10, walking with a frame. "
            "Paracetamol and enoxaparin. No wound complication."
        ),
        target_language="en",
        source_ids=["src-1", "src-2"],
    )
    verify_calls = [c for c in outcome.calls if c.logical_stage == "verify_complete_artifact"]
    assert verify_calls == []
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "context_capacity"
    assert outcome.artifact["delivery"] == "DOCTOR_DRAFT"
    assert not outcome.artifact["plan"]["phases"]



_CASE = (
    "68-year-old woman, five days after right total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame. "
    "Paracetamol and enoxaparin. No wound complication."
)


async def _run_plan(monkeypatch, statements, provider_class=None):
    from tests.bench import candidate_hooks
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", statements)
    provider = (provider_class or SchemaDrivenProvider)(hooks=dict(candidate_hooks.HOOKS))
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = await pipeline.run(case_text=_CASE, target_language="en", source_ids=["src-1", "src-2"])
    return outcome, provider


@pytest.mark.asyncio
async def test_a_large_plan_inside_one_answer_is_verified_completely_in_one_call(monkeypatch):
    """The large-plan fixture just inside the capacity: every claim the pipeline
    admitted reaches the one VERIFY request, and the plan proceeds verified."""
    sent: list[set[str]] = []
    from tests.bench.schema_double import SchemaDrivenProvider

    class Watching(SchemaDrivenProvider):
        async def call_with_tool(self, request):
            if request.generation_stage == "verify_complete_artifact":
                sent.append({c["claim_path"] for c in json.loads(request.user_message)["claims"]})
            return await super().call_with_tool(request)

    outcome, provider = await _run_plan(monkeypatch, 200, Watching)
    assert outcome.disposition == "PROCEED", outcome.failure
    verify_calls = [c for c in outcome.calls if c.logical_stage == "verify_complete_artifact"]
    assert len(verify_calls) == 1 and len(sent) == 1
    assert len(sent[0]) >= 200
    statements = [p for p in sent[0] if p.startswith("statements.")]
    assert len(statements) >= 200, "no authored statement was left out of the one call"


@pytest.mark.asyncio
async def test_a_verify_input_the_model_cannot_hold_ends_as_a_typed_draft(monkeypatch):
    """The provider refuses the request as larger than its context window: the
    one call ends the run as context_capacity, a doctor draft carrying no
    authored content, never a plan presented as verified."""
    from app.features.plan_generation.domain.errors import ContextOverflowError
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.never_fail_support import no_authored_content

    attempts: list[str] = []

    class Overflows(SchemaDrivenProvider):
        async def call_with_tool(self, request):
            if request.generation_stage == "verify_complete_artifact":
                attempts.append(request.generation_stage)
                raise ContextOverflowError("input exceeds the model's context window")
            return await super().call_with_tool(request)

    outcome, provider = await _run_plan(monkeypatch, 200, Overflows)
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "context_capacity"
    assert outcome.artifact["delivery"] == "DOCTOR_DRAFT"
    assert no_authored_content(outcome.artifact)
    assert attempts == ["verify_complete_artifact"], "one request, nothing re-sent smaller"


@pytest.mark.asyncio
async def test_a_failed_verify_call_reaches_outcome_calls_once(monkeypatch):
    """Was: two failed verify batches both reach outcome.calls. The one failed
    call reaches it exactly once, and the job ends typed."""
    from tests.bench.schema_double import SchemaDrivenProvider

    class VerifyAlwaysFails(SchemaDrivenProvider):
        async def call_with_tool(self, request):
            if request.generation_stage == "verify_complete_artifact":
                raise ToolCallMissingError("injected")
            return await super().call_with_tool(request)

    outcome, provider = await _run_plan(monkeypatch, 200, VerifyAlwaysFails)
    assert outcome.disposition == "TECHNICAL_FAILURE"
    verify_calls = [c for c in outcome.calls if c.logical_stage == "verify_complete_artifact"]
    assert len(verify_calls) == 1


@pytest.mark.asyncio
async def test_an_envelope_failure_of_the_one_call_is_recorded_as_its_billed_call():
    """Was: an envelope failure in batch 0 and a call failure in batch 1 both
    reach completed_calls. The one call returned an envelope the contract
    refuses: the layer fails typed and the billed call is still recorded."""

    class BadEnvelope(ConcurrencyProvider):
        async def call_with_tool(self, request):
            self.requests.append(request)
            return dataclass_replace(
                response(), tool_input={"contract_version": CONTRACT_VERSION, "verdicts": []}
            )

    provider = BadEnvelope()
    with pytest.raises(LayerCallFailed) as raised:
        await _pipeline(provider)._verify(
            statements=_claims(MAX_VERIFY_BATCH + 50),
            assessment={},
            pack=[],
            target_language="en",
            signal=CaseSignal(claim_count=MAX_VERIFY_BATCH + 50),
        )
    assert len(provider.requests) == 1
    assert len(raised.value.completed_calls) == 1


@pytest.mark.asyncio
async def test_the_verify_segment_books_the_calls_wall_time(monkeypatch):
    """Was: books wall time, not summed batch latency. One 0.3 s call books ~0.3 s."""
    from tests.bench.schema_double import SchemaDrivenProvider

    class SlowVerify(SchemaDrivenProvider):
        async def call_with_tool(self, request):
            result = await super().call_with_tool(request)
            if request.generation_stage == "verify_complete_artifact":
                await asyncio.sleep(0.3)
                result = dataclass_replace(result, latency_ms=300)
            return result

    outcome, _ = await _run_plan(monkeypatch, 200, SlowVerify)
    verify_calls = [c for c in outcome.calls if c.logical_stage == "verify_complete_artifact"]
    assert len(verify_calls) == 1
    booked = outcome.segment_seconds["llm:verify_complete_artifact"]
    assert 0.25 < booked < 0.45


# ── Minor 3: named risks 2 and 3, each with its own test ────────────────────


@pytest.mark.asyncio
async def test_the_verdicts_keep_the_submitted_claim_order():
    """Was: batch 1 finishing before batch 0 gives the same merged result. With
    one call the verdicts are still ordered by the submitted claims, never by
    the order the verifier wrote them."""

    class Reversed(ConcurrencyProvider):
        async def call_with_tool(self, request):
            result = await CapacityProvider.call_with_tool(self, request)
            answer = dict(result.tool_input)
            answer["verdicts"] = list(reversed(answer["verdicts"]))
            return dataclass_replace(result, tool_input=answer)

    count = MAX_VERIFY_BATCH + 50
    claims = _claims(count)
    verdicts, calls = await _pipeline(CandidateRecoveryProvider(Reversed(), sleep=no_sleep))._verify(
        statements=claims,
        assessment={},
        pack=[],
        target_language="en",
        signal=CaseSignal(claim_count=count),
    )
    assert [call.physical_index for call in calls] == [0]
    assert [row["claim_path"] for row in verdicts] == [c["claim_path"] for c in claims]


@pytest.mark.asyncio
async def test_cancelling_the_run_cancels_the_one_verification_call():
    """Was: cancelling mid-gather stops an undispatched sibling. There is no
    sibling: the one in-flight call is actually cancelled, not abandoned, and
    nothing else is dispatched after it."""

    class Blocking(ConcurrencyProvider):
        async def call_with_tool(self, request):
            self.requests.append(request)
            self.in_flight += 1
            try:
                await asyncio.sleep(10)  # cancelled long before this returns
            finally:
                self.in_flight -= 1

    count = MAX_VERIFY_BATCH + 50
    provider = Blocking()
    task = asyncio.ensure_future(
        _pipeline(CandidateRecoveryProvider(provider, sleep=no_sleep))._verify(
            statements=_claims(count),
            assessment={},
            pack=[],
            target_language="en",
            signal=CaseSignal(claim_count=count),
        )
    )
    await asyncio.sleep(0.02)
    assert len(provider.requests) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.02)
    assert len(provider.requests) == 1
    assert provider.in_flight == 0
