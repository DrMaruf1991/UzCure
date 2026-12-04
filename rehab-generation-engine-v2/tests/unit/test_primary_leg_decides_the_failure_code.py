"""The code stored on a failed job must describe the provider that would serve it.

Live job 4c1dbf58 (2026-09-01), the first failure recorded after the fallback
chain began naming every leg:

    openai     TimeoutError: generation exceeded per-call deadline of 300s
    anthropic  BadRequestError 400 "Your credit balance is too low"
    gemini     429 "You exceeded your current quota"

and the job was stored as PROVIDER_RATE_LIMIT -- "the request may be retried
later". Both halves of that are wrong. The funded provider TIMED OUT on an
oversized case; the two that reported quota problems are unfunded fallbacks that
never serve traffic. A doctor told to retry would retry forever.

Two reasons the old walk got it wrong, and both had to be fixed:
  * it could only reach the LAST leg through __cause__, and
  * it skipped anything not "provider-shaped" -- a bare TimeoutError has no
    status_code and comes from asyncio, so it was invisible even where present.
"""

from __future__ import annotations

from app.features.plan_generation.jobs.worker import (
    _classify_provider_cause,
    _primary_leg_exception_name,
)


class _Gemini429(Exception):
    status_code = 429
    __module__ = "google.genai.errors"


_REAL_MESSAGE = (
    "No configured generation provider is currently available. Legs: openai: "
    "TimeoutError: OpenAILLMProvider generation exceeded per-call deadline of "
    "300s || anthropic: LLMUpstreamError: No configured generation provider is "
    "currently available. Legs: anthropic: BadRequestError: Error code: 400 - "
    "'Your credit balance is too low to access the Anthropic API'"
)


def _real_chain_error() -> BaseException:
    try:
        raise _Gemini429(
            "429 RESOURCE_EXHAUSTED. You exceeded your current quota, please "
            "check your plan and billing details."
        )
    except _Gemini429 as cause:
        wrapped = Exception(_REAL_MESSAGE)
        wrapped.__cause__ = cause
        return wrapped


def test_the_primary_leg_is_identified_from_the_chain_summary():
    assert _primary_leg_exception_name(_real_chain_error()) == "TimeoutError"


def test_no_legs_summary_yields_no_primary():
    assert _primary_leg_exception_name(Exception("something else")) is None


def test_a_timed_out_primary_is_not_reported_as_a_rate_limit():
    code, message = _classify_provider_cause(_real_chain_error())
    assert code == "PROVIDER_TIMEOUT", (
        "the funded provider timed out; calling it a rate limit sends the "
        "clinician to retry something that cannot succeed"
    )
    assert "retrying unchanged is unlikely to help" in message


def test_a_genuine_rate_limit_is_still_classified_as_one():
    """The primary-leg rule must not swallow the case it does not apply to."""

    class _Busy(Exception):
        status_code = 429
        __module__ = "openai"

    try:
        raise _Busy("429 Too Many Requests")
    except _Busy as exc:
        code, _ = _classify_provider_cause(exc)
    assert code == "PROVIDER_RATE_LIMIT"


def _chain_with_primary(primary_text: str) -> BaseException:
    """A real fallback chain whose PRIMARY leg reads *primary_text*.

    The tail is the live shape: two unfunded fallbacks, the last of which is a
    429. Any classifier that looks at the last leg sees a rate limit.
    """
    message = (
        "No configured generation provider is currently available. Legs: openai: "
        + primary_text
        + " || anthropic: BadRequestError: Error code: 400 - 'Your credit "
        "balance is too low to access the Anthropic API'"
    )
    try:
        raise _Gemini429(
            "429 RESOURCE_EXHAUSTED. You exceeded your current quota, please "
            "check your plan and billing details."
        )
    except _Gemini429 as cause:
        wrapped = Exception(message)
        wrapped.__cause__ = cause
        return wrapped


def test_a_primary_leg_that_ran_out_of_budget_is_LLM_TRUNCATED():
    """LIVE, job 05dae346 (2026-09-02). The stored code was
    PROVIDER_RATE_LIMIT -- "may be retried later" -- when the chain read:

        openai     ToolCallMissingError: exhausted its reasoning-inclusive
                   24576-token ceiling for 'submit_claim_corrections'
        anthropic  credit balance is too low
        gemini     429 RESOURCE_EXHAUSTED

    The primary did not decline to answer; it ran out of output budget
    mid-answer. The 429 came from two unfunded fallbacks that will never serve
    this request, and it won the label.

    v1.1 §13 names LLM_TRUNCATED separately from an empty/absent tool call
    because the two need OPPOSITE remedies: an absent result is usually
    transient and worth retrying, truncation means the answer did not fit and an
    identical retry fails identically.
    """
    code, message = _classify_provider_cause(
        _chain_with_primary(
            "ToolCallMissingError: OpenAI Responses API exhausted its "
            "reasoning-inclusive 24576-token ceiling for "
            "'submit_claim_corrections'"
        )
    )
    assert code == "LLM_TRUNCATED", f"got {code}"
    assert "budget" in message.lower()
    assert "same way" in message.lower()


def test_a_genuinely_absent_tool_call_stays_transient_and_retryable():
    """The other half of the split: no structured result at all."""
    code, message = _classify_provider_cause(
        _chain_with_primary("ToolCallMissingError: model returned no tool call")
    )
    assert code == "TOOL_CALL_MISSING", f"got {code}"
    assert "retry is reasonable" in message.lower()


def test_the_two_are_classified_differently():
    """Truncation is an OUTPUT failure; an absent call is a provider blip."""
    from app.services.generation_episode import (
        FAILURE_TRANSIENT,
        FAILURE_VALIDATION,
        class_for_code,
    )

    assert class_for_code("LLM_TRUNCATED") == FAILURE_VALIDATION
    assert class_for_code("TOOL_CALL_MISSING") == FAILURE_TRANSIENT


def test_a_genuine_rate_limit_on_the_primary_still_says_so():
    """The narrowing must not swallow the case the code exists for."""
    code, _ = _classify_provider_cause(
        _chain_with_primary("RateLimitError: 429 Too Many Requests")
    )
    assert code == "PROVIDER_RATE_LIMIT", f"got {code}"
