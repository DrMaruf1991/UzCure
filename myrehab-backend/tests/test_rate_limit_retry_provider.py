"""Regression: a transient provider 429 must not discard a deep generation.

Reproduces job 6acd045c (RU leg, v1.1 acceptance run): the provider chain
raised LLMUpstreamError wrapping a 429 RESOURCE_EXHAUSTED, and the generation
died with attempt_count=1 after nine completed stages and 166k billed tokens.

These tests fail against the pre-fix code path (no retry existed anywhere).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import pytest

from app.features.plan_generation.infrastructure import rate_limit_retry_provider as M
from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
    RateLimitRetryLLMProvider,
    is_quota_exhausted,
    is_rate_limited,
)


class LLMUpstreamishError(Exception):
    """Stand-in with the same shape: the 429 is only reachable via __cause__."""


class Gemini429(Exception):
    status_code = 429


@dataclass
class _Req:
    generation_stage: str = "claim_grounding_correction"


class _Chain:
    """Fails with the live error `fail_times` times, then succeeds."""

    def __init__(self, fail_times: int, exc: BaseException | None = None) -> None:
        self.fail_times = fail_times
        self.calls = 0
        self._exc = exc

    async def call_with_tool(self, request):
        self.calls += 1
        if self.calls <= self.fail_times:
            if self._exc is not None:
                raise self._exc
            try:
                # A genuinely TRANSIENT limit: capacity right now, not an
                # unfunded account. The original fixture used the quota/billing
                # wording, which is a different failure with a different correct
                # response, and made this test assert the wrong contract.
                raise Gemini429(
                    "429 Too Many Requests: rate limit exceeded for this model, "
                    "please retry shortly"
                )
            except Gemini429 as cause:
                raise LLMUpstreamishError(
                    "No configured generation provider is currently available."
                ) from cause
        return "PLAN"


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch):
    """Assert on retry BEHAVIOUR, not on wall-clock (backoff -> 0s)."""
    monkeypatch.setattr(M, "_BACKOFF_SECONDS", (0.0, 0.0, 0.0))


def test_wrapped_429_is_detected_through_the_cause_chain():
    try:
        raise Gemini429("429 Too Many Requests: rate limit exceeded")
    except Gemini429 as cause:
        wrapped = LLMUpstreamishError("No configured generation provider")
        wrapped.__cause__ = cause
    assert is_rate_limited(wrapped) is True


def test_hard_failure_is_not_mistaken_for_a_rate_limit():
    assert is_rate_limited(ValueError("invalid tool schema")) is False


def test_transient_rate_limit_is_retried_and_the_generation_survives():
    chain = _Chain(fail_times=1)
    provider = RateLimitRetryLLMProvider(chain)
    result = asyncio.run(provider.call_with_tool(_Req()))
    assert result == "PLAN"
    assert chain.calls == 2, "must retry the failed leg once, not fail on the first 429"


def test_non_rate_limit_error_is_raised_immediately_without_retry():
    chain = _Chain(fail_times=99, exc=ValueError("bad request"))
    provider = RateLimitRetryLLMProvider(chain)
    with pytest.raises(ValueError):
        asyncio.run(provider.call_with_tool(_Req()))
    assert chain.calls == 1, "a hard rejection must not burn quota on retries"


def test_persistent_rate_limit_still_fails_and_does_not_loop_forever():
    chain = _Chain(fail_times=99)
    provider = RateLimitRetryLLMProvider(chain)
    with pytest.raises(LLMUpstreamishError):
        asyncio.run(provider.call_with_tool(_Req()))
    assert chain.calls == M._MAX_ATTEMPTS + 1


def test_inner_attribute_is_named_inner_so_model_reporting_still_walks_through():
    # llm_factory.active_primary_model() walks `_inner`; renaming it would make
    # the reported model silently become "".
    assert hasattr(RateLimitRetryLLMProvider(object()), "_inner")


# ── An unfunded account is NOT a busy provider ────────────────────────────
#
# Proven live 2026-09-01, job 8785bf8e on build 767cecb — the build that already
# carried this retry:
#
#     429 RESOURCE_EXHAUSTED
#     "You exceeded your current quota, please check your plan and billing
#      details"   (ai.google.dev/gemini-api/docs/rate-limits)
#     duration 680s, outcome still PROVIDER_RATE_LIMIT
#
# The first version of this module listed "exceeded your current quota" among
# the RETRYABLE markers, so it backed off three times against a permanently
# exhausted account: wall-clock and extra billed failures spent on an outcome
# that no backoff can change. Quota exhaustion needs a billing console, not a
# longer sleep.


class Quota429(Exception):
    status_code = 429


def _quota_error() -> BaseException:
    try:
        raise Quota429(
            "429 RESOURCE_EXHAUSTED. You exceeded your current quota, please "
            "check your plan and billing details."
        )
    except Quota429 as cause:
        wrapped = LLMUpstreamishError(
            "No configured generation provider is currently available."
        )
        wrapped.__cause__ = cause
        return wrapped


def test_account_quota_exhaustion_is_recognised_through_the_chain():
    assert is_quota_exhausted(_quota_error()) is True


def test_quota_exhaustion_is_not_treated_as_a_transient_rate_limit():
    """It arrives as 429, so the status code alone must not decide."""
    assert is_rate_limited(_quota_error()) is False


def test_quota_exhaustion_fails_immediately_without_burning_retries():
    exhausted = _quota_error()

    class _Chain:
        def __init__(self) -> None:
            self.calls = 0

        async def call_with_tool(self, request):
            self.calls += 1
            raise exhausted

    chain = _Chain()
    provider = RateLimitRetryLLMProvider(chain)
    with pytest.raises(LLMUpstreamishError):
        asyncio.run(provider.call_with_tool(_Req()))
    assert chain.calls == 1, (
        "no backoff funds an account; retrying quota exhaustion only spends "
        "wall-clock and extra billed failures"
    )


def test_a_genuine_rate_limit_is_still_retried():
    """The narrowing must not disable the case this module exists for."""
    chain = _Chain(fail_times=1)
    provider = RateLimitRetryLLMProvider(chain)
    assert asyncio.run(provider.call_with_tool(_Req())) == "PLAN"
    assert chain.calls == 2


# ── A chain failure is not one failure ────────────────────────────────────
#
# FallbackLLMProvider now names every leg it tried, so one exception can carry
# "the primary was rate-limited" AND "the last leg is out of quota" together.
# Before that, only the LAST leg survived, so a transient limit on OpenAI
# followed by a permanent quota exhaustion on Gemini was indistinguishable from
# quota exhaustion everywhere — and a generation a retry would have saved could
# be abandoned on the strength of a different provider's billing state.


def _mixed_chain_error() -> BaseException:
    """What the real chain now raises: OpenAI busy, Gemini unfunded."""
    try:
        raise Quota429(
            "429 RESOURCE_EXHAUSTED. You exceeded your current quota, please "
            "check your plan and billing details."
        )
    except Quota429 as cause:
        wrapped = LLMUpstreamishError(
            "No configured generation provider is currently available. Legs: "
            "openai: RateLimitError: 429 Too Many Requests: rate limit exceeded "
            "|| gemini: ClientError: 429 RESOURCE_EXHAUSTED. You exceeded your "
            "current quota, please check your plan and billing details."
        )
        wrapped.__cause__ = cause
        return wrapped


def test_a_recoverable_leg_wins_over_an_unfunded_one():
    err = _mixed_chain_error()
    assert is_rate_limited(err) is True, (
        "the primary was merely busy; another provider's billing state must not "
        "condemn a generation that a retry would serve"
    )
    assert is_quota_exhausted(err) is False, (
        "this is not a billing problem to report to an operator: one leg was "
        "simply rate-limited"
    )


def test_mixed_chain_is_actually_retried_end_to_end():
    err = _mixed_chain_error()

    class _Mixed:
        def __init__(self) -> None:
            self.calls = 0

        async def call_with_tool(self, request):
            self.calls += 1
            if self.calls == 1:
                raise err
            return "PLAN"

    chain = _Mixed()
    provider = RateLimitRetryLLMProvider(chain)
    assert asyncio.run(provider.call_with_tool(_Req())) == "PLAN"
    assert chain.calls == 2


def test_an_unfunded_anthropic_account_fails_at_once_under_the_alerted_log_line(caplog):
    """Anthropic has answered 400 "credit balance is too low" since 2026-09-01.

    The quota alert (P0-T2) counts traces that start with
    `llm_provider_quota_exhausted_not_retrying`; this pins that the line is
    written exactly once and that the chain is not retried.
    """

    class AnthropicBadRequest(Exception):
        status_code = 400

    exhausted = AnthropicBadRequest(
        "Error code: 400 - Your credit balance is too low to access the Anthropic API. "
        "Please go to Plans & Billing to upgrade or purchase credits."
    )

    class _Chain:
        calls = 0

        async def call_with_tool(self, request):
            _Chain.calls += 1
            raise exhausted

    with caplog.at_level(logging.ERROR, logger=M.__name__):
        with pytest.raises(AnthropicBadRequest):
            asyncio.run(RateLimitRetryLLMProvider(_Chain()).call_with_tool(_Req()))

    assert _Chain.calls == 1
    alerted = [
        r.getMessage()
        for r in caplog.records
        if r.getMessage().startswith("llm_provider_quota_exhausted_not_retrying")
    ]
    assert len(alerted) == 1
