"""Provider failure kind survives the candidate boundary without error prose."""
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


@pytest.mark.asyncio
@pytest.mark.parametrize("error,expected", [
    (ProviderError(402), "PROVIDER_AUTH_FAILURE"),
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
    with pytest.raises(CandidateTechnicalFailure) as raised:
        to_generation_outcome(outcome, "en")
    assert raised.value.code == expected
    assert "PRIVATE INPUT ECHO" not in raised.value.message
    assert "PRIVATE INPUT ECHO" not in _cause_chain(raised.value)
    assert outcome.artifact is None
    if expected in {"CONTEXT_OVERFLOW", "LLM_TRUNCATED", "CANDIDATE_DISPATCH_UNRESOLVED"}:
        assert class_for_code(expected) != "transient"


@pytest.mark.asyncio
async def test_wrapped_provider_cause_survives_without_replaying_exhausted_chain():
    error = LLMUpstreamError("PRIVATE INPUT ECHO")
    error.__cause__ = ProviderError(402)
    provider = SequenceProvider(error)
    outcome = await _pipeline(CandidateRecoveryProvider(provider, sleep=no_sleep)).run(
        case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    with pytest.raises(CandidateTechnicalFailure) as raised:
        to_generation_outcome(outcome, "en")
    assert raised.value.code == "PROVIDER_AUTH_FAILURE"
    assert len(provider.requests) == 1


@pytest.mark.asyncio
async def test_candidate_truncation_adapts_before_any_backup_dispatch():
    from dataclasses import replace
    from app.features.plan_generation.infrastructure.fallback_provider import FallbackLLMProvider
    from tests.unit.test_candidate_durable_recovery import request, response

    primary = SequenceProvider(ToolCallMissingError("output limit", code="LLM_TRUNCATED"), response())
    backup = SequenceProvider(response())
    chain = FallbackLLMProvider(primary=primary, fallback=backup)
    await CandidateRecoveryProvider(chain, sleep=no_sleep).call_with_tool(replace(request(), force_tool=True))
    assert len(primary.requests) == 2 and not backup.requests
    assert primary.requests[1].max_output_tokens > primary.requests[0].max_output_tokens


@pytest.mark.asyncio
async def test_flagged_truncated_response_keeps_truncation_kind_after_recovery_budget():
    """C2: one technical retry per stage (MAX_TECHNICAL_RETRIES_PER_STAGE = 1,
    CandidateRecoveryProvider.MAX_ATTEMPTS = 2), so two truncations end the layer."""
    from dataclasses import replace
    from tests.unit.test_candidate_durable_recovery import request, response
    truncated = replace(response(), truncated=True)
    provider = SequenceProvider(truncated, truncated, truncated)
    with pytest.raises(ToolCallMissingError) as caught:
        await CandidateRecoveryProvider(provider, sleep=no_sleep).call_with_tool(request())
    assert caught.value.code == "LLM_TRUNCATED"
    assert len(provider.requests) == 2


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
    """The leg spends the layer's one retry on an overloaded 5xx; the stage
    must not replay it. At most 2 physical calls for the whole layer, not
    2 (leg) x 3 (stage attempts) = 6 — the whole hard cap on one layer."""
    from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
        RateLimitRetryLLMProvider,
    )
    from tests.unit.test_candidate_durable_recovery import request

    leaf = SequenceProvider(*[VendorError(status, message) for _ in range(4)])
    leg = RateLimitRetryLLMProvider(leaf, sleep=no_sleep)
    with pytest.raises(VendorError):
        await CandidateRecoveryProvider(leg, sleep=no_sleep).call_with_tool(request())
    assert len(leaf.requests) == 2
