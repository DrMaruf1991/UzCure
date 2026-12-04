"""LM-18 / OM-22 / H1-N8: concurrent rate-limited calls do not retry in lockstep.

Forensic: 18 HTTP 429s turned into 7 failed jobs. A 429 that stated Retry-After
was waited EXACTLY that long by every caller (jitter was added only to the
default backoff table, rate_limit_retry_provider.py:283-288), so every generation
that hit the cap together retried together and hit it again. And a generation
that started inside the provider's stated window dispatched straight into it:
nothing in the process knew the provider had asked for a pause.

Under the three-call contract (owner, 2026-10-09) a 429 is never re-sent: the
rate-limited request is its stage's one call and fails typed at once, so no
caller retries at all, in lockstep or otherwise. That makes the second half
MORE important, not less: a stated pause must hold every NEW dispatch through
the same provider until it ends (bounded by each request's own deadline
budget), because a generation that dispatches into the window loses its call.
"""

from __future__ import annotations

import asyncio

import httpx
import openai
import pytest

from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.infrastructure import rate_limit_retry_provider as retry
from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
    RateLimitRetryLLMProvider,
)


def _429(after: str):
    req = httpx.Request("POST", "https://api.openai.com/v1/responses")
    resp = httpx.Response(
        429, request=req, headers={"retry-after": after}, json={"error": {"message": "rate limit reached"}}
    )
    return openai.RateLimitError("rate limit reached", response=resp, body=None)


class _Leaf:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    async def call_with_tool(self, req):
        self.calls += 1
        result = self.outcomes.pop(0) if self.outcomes else "ok"
        if isinstance(result, BaseException):
            raise result
        return result


def _request():
    return LLMRequest(
        system=[],
        user_message="case",
        tool_schema={"type": "object"},
        tool_name="author_grounded_rehabilitation_plan",
        generation_stage="author_grounded_rehabilitation_plan",
        routing_tier="balanced",
    )


def test_a_rate_limited_call_is_never_re_sent_by_any_caller():
    """Was: a stated Retry-After is a floor with jitter, not a shared instant.
    Eight concurrent calls each meet a 429: each fails at once, typed, after
    exactly one dispatch, and none sleeps to retry."""
    waits: list[float] = []

    async def sleep(seconds):
        waits.append(seconds)

    leaves = [_Leaf(_429("7"), "ok") for _ in range(8)]

    async def one(leaf):
        with pytest.raises(openai.RateLimitError):
            await RateLimitRetryLLMProvider(leaf, sleep=sleep).call_with_tool(_request())

    async def many():
        await asyncio.gather(*(one(leaf) for leaf in leaves))

    asyncio.run(many())
    assert [leaf.calls for leaf in leaves] == [1] * 8
    assert waits == [], "a rate-limited call waited to buy a second request"


def test_a_stated_pause_holds_other_dispatches_through_the_same_provider():
    """Job A's one call meets a 429 stating a 30 s pause and fails typed. Job B
    starts inside that pause: it waits for it instead of dispatching into the
    cap and losing its own one call."""
    slept_a: list[float] = []
    slept_b: list[float] = []

    async def sleep_a(seconds):
        slept_a.append(seconds)

    async def sleep_b(seconds):
        slept_b.append(seconds)

    gate = retry.RateLimitGate()
    leaf_a = _Leaf(_429("30"), "ok")
    leaf_b = _Leaf("ok")

    async def run():
        with pytest.raises(openai.RateLimitError):
            await RateLimitRetryLLMProvider(leaf_a, sleep=sleep_a, gate=gate).call_with_tool(_request())
        await RateLimitRetryLLMProvider(leaf_b, sleep=sleep_b, gate=gate).call_with_tool(_request())

    asyncio.run(run())
    assert leaf_a.calls == 1 and slept_a == [], "A's 429 is its one call; it never waits to retry"
    assert slept_b and slept_b[0] >= 29.0, "B dispatched inside the provider's stated pause"
    assert leaf_b.calls == 1
