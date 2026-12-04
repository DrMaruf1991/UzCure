"""An empty provider account is a billing failure, said once, never a rate limit to wait out.

Found live on staging (2026-10-01): the OpenAI organisation behind staging and production
ran out of credit. Every generation's first call got

    429 "You have no credits remaining. Add credits to continue using the API at
         https://platform.openai.com/settings/organization/billing/."

and the engine (1) slept ~22 s and sent a second call certain to fail, (2) stored the job as
PROVIDER_RATE_LIMIT, "may be retried later", retryable, and (3) the boot preflight called the
account "transient". Three classifiers answered "is the account out of credit?" with three
rule sets, and none recognised this reply: llm_error_classifier.classify_provider_failure
returned TRANSIENT for every 429 before it looked at the account at all.

The exception here is the real SDK exception, built from the verbatim live reply. Its `type`
is left unknown: the live reply's type was never recorded (the log cut it off), and the
behaviour must not depend on it.
"""

from __future__ import annotations

import asyncio

import httpx
import openai
import pytest

from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
    RateLimitRetryLLMProvider,
    is_quota_exhausted,
)
from app.features.plan_generation.jobs.worker import _classify_provider_cause
from app.services.llm_error_classifier import ProviderFailureKind, classify_provider_failure

LIVE = (
    "You have no credits remaining. Add credits to continue using the API at "
    "https://platform.openai.com/settings/organization/billing/."
)
BUSY = (
    "Rate limit reached for gpt-5 in organization org-x on tokens per min (TPM): "
    "Limit 30000, Used 29800, Requested 900. Please try again in 1.6s."
)


def _rate_limit_error(message: str, *, type_: str | None, code: str | None) -> openai.RateLimitError:
    body = {"error": {"message": message, "type": type_, "param": None, "code": code}}
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    response = httpx.Response(429, request=request, json=body)
    return openai.RateLimitError(f"Error code: 429 - {body}", response=response, body=body)


EMPTY_ACCOUNT = [
    pytest.param(None, None, id="type-absent"),
    pytest.param("billing_error", None, id="type-unrecognised"),
    pytest.param("insufficient_quota", "insufficient_quota", id="type-insufficient_quota"),
]


@pytest.mark.parametrize(("type_", "code"), EMPTY_ACCOUNT)
def test_the_live_reply_is_an_unavailable_account(type_, code):
    exc = _rate_limit_error(LIVE, type_=type_, code=code)
    assert classify_provider_failure(exc).kind is ProviderFailureKind.ACCOUNT_UNAVAILABLE
    assert is_quota_exhausted(exc) is True


@pytest.mark.parametrize(("type_", "code"), EMPTY_ACCOUNT)
def test_the_job_is_told_to_check_billing_not_to_retry(type_, code):
    error_code, _message = _classify_provider_cause(_rate_limit_error(LIVE, type_=type_, code=code))
    assert error_code == "PROVIDER_QUOTA_EXHAUSTED"


@pytest.mark.parametrize(("type_", "code"), EMPTY_ACCOUNT)
def test_no_second_call_and_no_wait_is_spent_on_an_empty_account(type_, code):
    calls: list[object] = []
    sleeps: list[float] = []

    class Inner:
        async def call_with_tool(self, request):
            calls.append(request)
            raise _rate_limit_error(LIVE, type_=type_, code=code)

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    provider = RateLimitRetryLLMProvider(Inner(), sleep=sleep)
    with pytest.raises(openai.RateLimitError):
        asyncio.run(provider.call_with_tool(type("R", (), {"generation_stage": "assess_patient_context"})()))
    assert len(calls) == 1, "one call, not a retry certain to fail"
    assert sleeps == []


def test_a_busy_provider_is_still_a_rate_limit_and_is_waited_out():
    exc = _rate_limit_error(BUSY, type_="tokens", code="rate_limit_exceeded")
    assert classify_provider_failure(exc).kind is ProviderFailureKind.TRANSIENT_UNAVAILABLE
    assert is_quota_exhausted(exc) is False
    assert _classify_provider_cause(exc)[0] == "PROVIDER_RATE_LIMIT"


def test_an_unfunded_primary_in_a_chain_is_a_billing_failure_whatever_the_fallbacks_said():
    # The chain reaches its LAST leg through __cause__; the primary is the account that would
    # have served the request. Its own entry in the Legs: message decides.
    busy_fallback = _rate_limit_error(BUSY, type_="tokens", code="rate_limit_exceeded")
    chain = Exception(
        "No configured generation provider is currently available. Legs: openai: RateLimitError: "
        f"Error code: 429 - {LIVE} || gemini: ClientError: 429 Too Many Requests"
    )
    chain.__cause__ = busy_fallback
    assert _classify_provider_cause(chain)[0] == "PROVIDER_QUOTA_EXHAUSTED"


def test_a_wrapper_quoting_an_unfunded_leg_is_not_itself_unfunded():
    # The classifier judges an exception on its own structured reply; a message that merely
    # quotes another leg's billing text does not make this exception an unfunded account.
    wrapper = Exception("Legs: openai: RateLimitError: 429 Too Many Requests || gemini: " + LIVE)
    assert classify_provider_failure(wrapper).kind is not ProviderFailureKind.ACCOUNT_UNAVAILABLE
