"""RC-11 / A-CALL-2: verification is one call when the claims fit. On overflow
the batches are even and run concurrently, bounded like retrieval, and a
failed batch keeps its siblings' paid answers."""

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
from app.features.plan_generation.application.generation_condition import MAX_VERIFICATION_BATCHES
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
async def test_an_overflow_splits_evenly_and_runs_the_batches_together():
    provider, calls = await _verify(MAX_VERIFY_BATCH + 50)
    sizes = sorted(len(json.loads(req.user_message)["claims"]) for req in provider.requests)
    assert sizes == [85, 85]
    assert provider.peak == 2
    assert [call.physical_index for call in calls] == [0, 1]


@pytest.mark.asyncio
async def test_a_failed_batch_does_not_discard_the_answers_already_paid_for():
    class FirstBatchFails(ConcurrencyProvider):
        async def call_with_tool(self, request):
            if (
                json.loads(request.user_message)["claims"][0]["claim_path"]
                == "reassessment.0"
            ):
                self.requests.append(request)
                raise ToolCallMissingError("injected")
            return await super().call_with_tool(request)

    with pytest.raises(LayerCallFailed) as raised:
        await _pipeline(FirstBatchFails())._verify(
            statements=_claims(MAX_VERIFY_BATCH + 50),
            assessment={},
            pack=[],
            target_language="en",
            signal=CaseSignal(claim_count=MAX_VERIFY_BATCH + 50),
        )
    assert len(raised.value.completed_calls) == 1


# ── review fix round 1 ──────────────────────────────────────────────────────
# Important 2 (controller ruling): the batch count is capped at
# MAX_VERIFICATION_BATCHES (C2's own two-batch allowance). Claims beyond the
# cap are never dispatched -- not a third batch, not a hold -- they simply get
# no verdict, which is exactly how a claim the verifier never covered is
# already reported (VERIFIER_OMITTED_CLAIM, via run()'s existing omission
# check at candidate_pipeline.py:2294-2312). This test proves the pipeline
# stops at two calls and leaves the rest without a verdict for that path.
@pytest.mark.asyncio
async def test_claims_beyond_the_two_batch_cap_are_not_dispatched_and_are_omitted(caplog):
    total = MAX_VERIFY_BATCH * 4 + 1  # 481
    claims = _claims(total)
    provider = ConcurrencyProvider()
    with caplog.at_level("WARNING"):
        verdicts, calls = await _pipeline(
            CandidateRecoveryProvider(provider, sleep=no_sleep)
        )._verify(
            statements=claims,
            assessment={},
            pack=[],
            target_language="en",
            signal=CaseSignal(claim_count=total),
        )
    assert len(provider.requests) == MAX_VERIFICATION_BATCHES == 2
    assert len(calls) == 2
    verified = {row["claim_path"] for row in verdicts}
    all_paths = {row["claim_path"] for row in claims}
    dispatched = MAX_VERIFY_BATCH * MAX_VERIFICATION_BATCHES  # 240
    assert len(verified) == dispatched
    assert len(all_paths - verified) == total - dispatched  # 241 omitted
    warnings = [r for r in caplog.records if r.message.startswith("verification_capacity_exceeded")]
    assert len(warnings) == 1
    assert str(total) in warnings[0].message
    assert str(dispatched) in warnings[0].message
    # Never claim text in the structured warning.
    assert "Distinct statement" not in warnings[0].message


@pytest.mark.asyncio
async def test_run_level_overflow_beyond_the_cap_is_withheld_as_verifier_omitted_claim(monkeypatch):
    """Minor test gap (RC-11 fix round 2): the `_verify`-level test above
    proves no verdict comes back for an omitted claim; this proves what that
    does at the `run()` level -- no third batch is ever dispatched, and the
    omission is named, with the omitted paths on the record.

    C4 (P1-T9): the omission is a finding, never a hold. In this bench the
    claims past the cap include the plan's own leaves, so what remains after
    withholding them is not a plan, which is a technical failure."""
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
    assert len(verify_calls) == MAX_VERIFICATION_BATCHES  # never a third batch
    omitted = [f for f in outcome.findings if f.get("kind") == "verifier_omitted_claim"]
    assert omitted and all(f["outcome"] == "PROCEED" for f in omitted)
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "claim_unverified"
    # Comfortably more than the 400 - 240 = 160 statements the cap left
    # without a verdict; the omission is on the record, not silently dropped.
    assert len(outcome.withheld_paths) >= 100


# Important 1: every failed sibling's billed call must reach the raised
# failure's `completed_calls`, not only the one that gets re-raised -- run()
# appends only the raised failure's own `failed_call`, so a second (or third)
# sibling's record was silently dropped before this fix.
@pytest.mark.asyncio
async def test_two_call_failures_the_non_raised_sibling_reaches_completed_calls():
    # `run()` appends only the RAISED failure's own `failed_call`
    # (`:1485-1487`); `_verify()`'s `completed_calls` must carry every OTHER
    # sibling's record, so the two together give `run()` both. Two failing
    # batches: the raised one contributes via `failed.failed_call` (asserted
    # below, through `run()`), the other via `completed_calls`.
    class BothBatchesFail(ConcurrencyProvider):
        async def call_with_tool(self, request):
            self.requests.append(request)
            raise ToolCallMissingError("injected")

    with pytest.raises(LayerCallFailed) as raised:
        await _pipeline(BothBatchesFail())._verify(
            statements=_claims(MAX_VERIFY_BATCH + 50),
            assessment={},
            pack=[],
            target_language="en",
            signal=CaseSignal(claim_count=MAX_VERIFY_BATCH + 50),
        )
    assert len(raised.value.completed_calls) == 1
    assert all(isinstance(c, StageCall) for c in raised.value.completed_calls)


@pytest.mark.asyncio
async def test_two_failed_verify_batches_both_reach_outcome_calls(monkeypatch):
    """The end-to-end proof: `run()`'s `outcome.calls` holds every billed call,
    not only the one that got re-raised (Important 1)."""
    from tests.bench import candidate_hooks
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 200)

    class VerifyAlwaysFails(SchemaDrivenProvider):
        async def call_with_tool(self, request):
            if request.generation_stage == "verify_complete_artifact":
                raise ToolCallMissingError("injected")
            return await super().call_with_tool(request)

    pipeline = CandidatePipeline(
        llm=VerifyAlwaysFails(hooks=dict(candidate_hooks.HOOKS)),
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
    assert outcome.disposition == "TECHNICAL_FAILURE"
    verify_calls = [c for c in outcome.calls if c.logical_stage == "verify_complete_artifact"]
    assert len(verify_calls) == 2


@pytest.mark.asyncio
async def test_an_envelope_failure_in_batch_0_and_a_call_failure_in_batch_1_both_reach_completed_calls():
    class MixedFailures(ConcurrencyProvider):
        async def call_with_tool(self, request):
            claims = json.loads(request.user_message)["claims"]
            first_path = claims[0]["claim_path"]
            if first_path == "reassessment.0":
                # Batch 0: a physical call that returned, but whose envelope
                # fails validation (missing a required field).
                self.requests.append(request)
                return dataclass_replace(
                    response(),
                    tool_input={"contract_version": CONTRACT_VERSION, "verdicts": []},
                )
            if first_path == "reassessment.85":
                # Batch 1: a real provider failure.
                self.requests.append(request)
                raise ToolCallMissingError("injected")
            return await super().call_with_tool(request)

    with pytest.raises(LayerCallFailed) as raised:
        await _pipeline(MixedFailures())._verify(
            statements=_claims(MAX_VERIFY_BATCH + 50),
            assessment={},
            pack=[],
            target_language="en",
            signal=CaseSignal(claim_count=MAX_VERIFY_BATCH + 50),
        )
    assert len(raised.value.completed_calls) == 2


@pytest.mark.asyncio
async def test_the_verify_segment_books_wall_time_not_summed_batch_latency(monkeypatch):
    """Minor 1 (RC-11 fix round 1): concurrent batches' wall time is booked
    from the gather, not the sum of their latencies -- two ~50ms batches
    running together book close to 50ms, never their ~100ms sum."""
    from tests.bench import candidate_hooks
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 200)

    class SlowVerify(SchemaDrivenProvider):
        async def call_with_tool(self, request):
            result = await super().call_with_tool(request)
            if request.generation_stage == "verify_complete_artifact":
                await asyncio.sleep(0.3)
                result = dataclass_replace(result, latency_ms=300)
            return result

    pipeline = CandidatePipeline(
        llm=SlowVerify(hooks=dict(candidate_hooks.HOOKS)),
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
    assert len(verify_calls) == 2
    summed_latency_s = sum((c.latency_ms or 0) for c in verify_calls) / 1000
    assert summed_latency_s == pytest.approx(0.6, abs=0.05)
    booked = outcome.segment_seconds["llm:verify_complete_artifact"]
    # Tight bound (RC-11 fix round 2): the timer now wraps only the gather
    # (not all of `_verify()`), so concurrent 0.3s batches should book close
    # to 0.3s, not their 0.6s sum -- a small margin for real scheduling
    # jitter, not for setup work the gather no longer includes.
    assert booked < 0.45
    assert booked > 0.25


# ── Minor 3: named risks 2 and 3, each with its own test ────────────────────


@pytest.mark.asyncio
async def test_batch_1_finishing_before_batch_0_gives_the_same_merged_result():
    """Order independence (named risk 3): `gather` returns results in INPUT
    order, so the merge does not depend on which batch physically returns
    first."""

    class ReorderedCompletion(ConcurrencyProvider):
        async def call_with_tool(self, request):
            claims = json.loads(request.user_message)["claims"]
            # Batch 0 is the slow one; batch 1 finishes first despite starting
            # at the same time -- completion order is reversed from dispatch
            # (batch/index) order.
            self.in_flight += 1
            self.peak = max(self.peak, self.in_flight)
            try:
                slow = claims[0]["claim_path"] == "reassessment.0"
                await asyncio.sleep(0.03 if slow else 0.005)
                return await CapacityProvider.call_with_tool(self, request)
            finally:
                self.in_flight -= 1

    count = MAX_VERIFY_BATCH + 50
    claims = _claims(count)
    provider = ReorderedCompletion()
    verdicts, calls = await _pipeline(CandidateRecoveryProvider(provider, sleep=no_sleep))._verify(
        statements=claims,
        assessment={},
        pack=[],
        target_language="en",
        signal=CaseSignal(claim_count=count),
    )
    assert {row["claim_path"] for row in verdicts} == {row["claim_path"] for row in claims}
    # The merge is keyed by BATCH index, not arrival order, regardless of
    # which sibling physically returned first. `physical_index` alone does not
    # prove this -- it is just the `enumerate` position over whatever order
    # the merge iterates, so a merge in arrival order (`as_completed`) would
    # pass that check too (re-review, Minor). Verdict ORDER is the real
    # witness: an arrival-order merge would put batch 1's claims first.
    assert [call.physical_index for call in calls] == [0, 1]
    assert [row["claim_path"] for row in verdicts] == [c["claim_path"] for c in claims]


@pytest.mark.asyncio
async def test_cancelling_mid_gather_stops_an_undispatched_sibling_from_ever_dispatching(
    monkeypatch,
):
    """Cancellation (named risk 2): a sibling still waiting on the
    concurrency semaphore when the run is cancelled must never dispatch."""
    monkeypatch.setattr(CandidatePipeline, "_VERIFY_CONCURRENCY", 1)

    class Blocking(ConcurrencyProvider):
        async def call_with_tool(self, request):
            self.requests.append(request)
            self.in_flight += 1
            self.peak = max(self.peak, self.in_flight)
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
    await asyncio.sleep(0.02)  # batch 0 acquires the (size-1) semaphore and dispatches
    assert len(provider.requests) == 1  # batch 1 is still waiting on the semaphore
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.02)
    assert len(provider.requests) == 1  # the waiting sibling never dispatched
    # The in-flight batch 0 is also actually cancelled, not merely abandoned.
    assert provider.in_flight == 0
