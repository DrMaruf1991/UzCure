"""A 429's stated pause holds the next dispatch, though the call itself is not retried.

Three-call contract (2026-10-09): a 429 is not re-sent (_MAX_ATTEMPTS = 0). The
provider's Retry-After must still hold back every NEW dispatch through the same
provider (RateLimitGate, LM-18). The raise came before the pause was recorded:
after a 429 stating 7 s, gate.resume_at stayed 0.0 and the next job dispatched
straight into the limit (fork A, reproduced locally).
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.infrastructure import rate_limit_retry_provider as retry
from app.features.plan_generation.infrastructure.rate_limit_retry_provider import RateLimitRetryLLMProvider
from tests.unit.test_rate_limited_calls_do_not_retry_in_lockstep import _429, _Leaf, _request


def test_the_stated_pause_is_recorded_and_holds_the_next_job():
    gate = retry.RateLimitGate()
    slept_b: list[float] = []

    async def no_sleep(_seconds):
        return None

    async def sleep_b(seconds):
        slept_b.append(seconds)

    leaf_a, leaf_b = _Leaf(_429("7")), _Leaf("ok")

    async def run():
        with pytest.raises(Exception):
            await RateLimitRetryLLMProvider(leaf_a, sleep=no_sleep, gate=gate).call_with_tool(_request())
        assert gate.remaining() > 6.0, "the provider's stated pause was not recorded"
        await RateLimitRetryLLMProvider(leaf_b, sleep=sleep_b, gate=gate).call_with_tool(_request())

    asyncio.run(run())
    assert leaf_a.calls == 1, "a 429 is never re-sent"
    assert slept_b and slept_b[0] >= 6.0, "the next job dispatched inside the stated pause"
    assert leaf_b.calls == 1


def test_a_429_without_a_stated_pause_holds_nothing():
    """Positive control: no Retry-After, no invented pause."""
    gate = retry.RateLimitGate()

    async def no_sleep(_seconds):
        return None

    import httpx
    import openai

    req = httpx.Request("POST", "https://api.openai.com/v1/responses")
    bare = openai.RateLimitError(
        "rate limit reached", response=httpx.Response(429, request=req, json={}), body=None
    )

    async def run():
        with pytest.raises(Exception):
            await RateLimitRetryLLMProvider(_Leaf(bare), sleep=no_sleep, gate=gate).call_with_tool(_request())

    asyncio.run(run())
    assert gate.remaining() == 0.0
