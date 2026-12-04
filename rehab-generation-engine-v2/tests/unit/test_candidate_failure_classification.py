"""Provider failure kind survives the candidate boundary without error prose.

A paid request that reached the provider and failed is never bought again
(owner, 2026-10-09: exactly three paid calls, no retries): the run is the
doctor's draft at once, its provider code on the stop's record."""
from __future__ import annotations

import pytest

from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider, PendingDispatchUnresolved
from app.features.plan_generation.application.candidate_runner import CandidateTechnicalFailure, to_generation_outcome
from app.features.plan_generation.domain.errors import ContextOverflowError, LLMUpstreamError, ToolCallMissingError
from app.features.plan_generation.jobs.worker import _cause_chain
from app.services.generation_episode import class_for_code
from tests.unit.test_candidate_durable_recovery import no_sleep, SequenceProvider
from tests.unit.test_candidate_three_stage_pipeline import _pipeline, CASE


class ProviderError(Exception):
    def __init__(self, status):
        super().__init__("PRIVATE INPUT ECHO: patient source detail")
        self.status_code = status


def _assert_ai_request_failed_draft(outcome, provider, code):
    import json

    from app.features.plan_generation.application import doctor_draft
    from tests.never_fail_support import assert_delivered_as_draft

    assert len(provider.requests) == 1  # the stage's one paid request, never repeated
    assert outcome.paid_call_failed == "assess_patient_context"
    assert outcome.artifact["draft"]["technical_code"] == code
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.AI_REQUEST_FAILED)
    assert generated.plan.verdict.value == "technical_interruption"
    assert "PRIVATE INPUT ECHO" not in json.dumps(outcome.artifact, default=str)
    assert "PRIVATE INPUT ECHO" not in generated.plan.model_dump_json()


@pytest.mark.asyncio
@pytest.mark.parametrize("error,expected", [
    (ProviderError(402), "PROVIDER_QUOTA_EXHAUSTED"),
    (ProviderError(429), "PROVIDER_RATE_LIMIT"),
    (ProviderError(500), "PROVIDER_5XX"),
    (ContextOverflowError("PRIVATE INPUT ECHO"), "CONTEXT_OVERFLOW"),
    (ToolCallMissingError("PRIVATE INPUT ECHO", code="LLM_TRUNCATED"), "LLM_TRUNCATED"),
    (PendingDispatchUnresolved("PRIVATE INPUT ECHO"), "CANDIDATE_DISPATCH_UNRESOLVED"),
])
async def test_known_provider_failures_keep_their_code_without_plaintext_input(error, expected):
    provider = SequenceProvider(error, error, error)
    outcome = await _pipeline(CandidateRecoveryProvider(provider, sleep=no_sleep)).run(
        case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    if expected in {"CONTEXT_OVERFLOW", "LLM_TRUNCATED"}:
        # NEVER-FAIL d27 / d2: the case's own size or the model's output limit is
        # not waited out; it is a doctor draft that says so. The code is kept on
        # the stop's record, and no provider prose reaches the draft.
        import json

        from app.features.plan_generation.application import doctor_draft
        from tests.never_fail_support import assert_delivered_as_draft

        assert outcome.artifact["draft"]["technical_code"] == expected
        cause = (
            doctor_draft.OUTPUT_LIMIT
            if expected == "LLM_TRUNCATED"
            else doctor_draft.CONTEXT_CAPACITY + "_ASSESS"
        )
        generated = assert_delivered_as_draft(outcome, cause=cause)
        assert "PRIVATE INPUT ECHO" not in json.dumps(outcome.artifact, default=str)
        assert "PRIVATE INPUT ECHO" not in generated.plan.model_dump_json()
        assert class_for_code(expected) != "transient"
        return
    if expected in {"CANDIDATE_DISPATCH_UNRESOLVED", "PROVIDER_QUOTA_EXHAUSTED"}:
        # PROVIDER_QUOTA_EXHAUSTED: OWNER CONTRACT (2026-10-10) - no credit is
        # never an empty draft; the runner raises the code, the worker fails the job.
        with pytest.raises(CandidateTechnicalFailure) as raised:
            to_generation_outcome(outcome, "en")
        assert raised.value.code == expected
        assert "PRIVATE INPUT ECHO" not in raised.value.message
        assert "PRIVATE INPUT ECHO" not in _cause_chain(raised.value)
        assert outcome.artifact is None
        assert class_for_code(expected) != "transient" or expected == "PROVIDER_QUOTA_EXHAUSTED"
        return
    # EXACTLY THREE PAID CALLS, NO RETRY (owner, 2026-10-09): a request that
    # reached the provider and failed is not bought again after a wait. The job
    # ends at once as the doctor's draft that says so; the provider's code is
    # kept on the stop's record and none of its prose reaches the draft.
    _assert_ai_request_failed_draft(outcome, provider, expected)


@pytest.mark.asyncio
async def test_wrapped_provider_cause_survives_without_replaying_exhausted_chain():
    error = LLMUpstreamError("PRIVATE INPUT ECHO")
    error.__cause__ = ProviderError(402)
    provider = SequenceProvider(error)
    outcome = await _pipeline(CandidateRecoveryProvider(provider, sleep=no_sleep)).run(
        case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    # A 402 is an unfunded account (owner contract 2026-10-10): no draft; the
    # runner raises PROVIDER_QUOTA_EXHAUSTED and the worker fails the job at once.
    assert len(provider.requests) == 1 and outcome.artifact is None
    with pytest.raises(CandidateTechnicalFailure) as raised:
        to_generation_outcome(outcome, "en")
    assert raised.value.code == "PROVIDER_QUOTA_EXHAUSTED"
    assert "PRIVATE INPUT ECHO" not in raised.value.message


@pytest.mark.asyncio
async def test_flagged_truncated_response_keeps_truncation_kind_without_a_retry():
    """No retry of any kind (owner, 2026-10-09; CandidateRecoveryProvider.MAX_ATTEMPTS
    = 1): the first truncation ends the layer with its own kind."""
    from dataclasses import replace
    from tests.unit.test_candidate_durable_recovery import request, response
    truncated = replace(response(), truncated=True)
    provider = SequenceProvider(truncated, truncated, truncated)
    with pytest.raises(ToolCallMissingError) as caught:
        await CandidateRecoveryProvider(provider, sleep=no_sleep).call_with_tool(request())
    assert caught.value.code == "LLM_TRUNCATED"
    assert CandidateRecoveryProvider.MAX_ATTEMPTS == 1
    assert len(provider.requests) == 1


class VendorError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status_code = status


@pytest.mark.parametrize(
    "status,message",
    [
        (503, "The engine is currently overloaded, please try again later."),
        (529, "Overloaded"),
    ],
    ids=["openai-503-overloaded", "anthropic-529-overloaded"],
)
def test_recoverable_excludes_an_overloaded_5xx_the_leg_already_retried(status, message):
    """C2: `RateLimitRetryLLMProvider` already retries anything `is_rate_limited`
    matches — including these real vendor "overloaded" 503/529 texts — once,
    on its own leg. `_recoverable` must not spend a second, stage-level retry
    on the identical failure."""
    from app.features.plan_generation.application.candidate_recovery import _recoverable

    assert _recoverable(VendorError(status, message)) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,message",
    [
        (503, "The engine is currently overloaded, please try again later."),
        (529, "Overloaded"),
    ],
    ids=["openai-503-overloaded", "anthropic-529-overloaded"],
)
async def test_an_overloaded_5xx_already_retried_by_the_leg_is_not_replayed_by_the_stage(
    status, message
):
    """Neither the leg nor the stage replays an overloaded 5xx (owner,
    2026-10-09: exactly three paid calls, no retries): ONE physical call for the
    whole layer, never 2 (leg) x 3 (stage attempts) = 6."""
    from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
        RateLimitRetryLLMProvider,
    )
    from tests.unit.test_candidate_durable_recovery import request

    leaf = SequenceProvider(*[VendorError(status, message) for _ in range(4)])
    leg = RateLimitRetryLLMProvider(leaf, sleep=no_sleep)
    with pytest.raises(VendorError):
        await CandidateRecoveryProvider(leg, sleep=no_sleep).call_with_tool(request())
    assert len(leaf.requests) == 1
