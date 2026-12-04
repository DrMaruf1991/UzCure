"""The technical retry waits at least the provider's stated pause, with jitter
(ledger LM-18 / OM-22 / H1-N8 remainder).

`CandidateRecoveryProvider` slept a fixed 1 s / 2 s / 4 s before its one retry,
whatever Retry-After the failed response carried and identically for every
concurrent generation. Under the three-call contract (owner, 2026-10-09) there
is no retry to wait for: a failure that states a pause surfaces at once as the
layer's typed failure, nothing sleeps and nothing is re-sent (the stated pause
holds NEW dispatches through the leaf's shared gate instead). Driven through the
real recovery provider with a recorded answer; no provider is contacted.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import candidate_recovery
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.ports import LLMResponse
from app.features.plan_generation.infrastructure import rate_limit_retry_provider
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint, request


class _StatedPause(TimeoutError):
    """A transient failure whose response says when to come back."""

    def __init__(self, seconds):
        super().__init__("the upstream asked for a pause")
        self.response = SimpleNamespace(headers={"retry-after": str(seconds)})


def _answer():
    return LLMResponse(
        tool_input={"facts": []}, raw_text="", input_tokens=1, output_tokens=1,
        cache_read_tokens=0, cache_creation_tokens=0, latency_ms=1, model="recorded",
        estimated_cost_usd=0.0,
    )


class _FailsOnceThenAnswers:
    def __init__(self, exc):
        self.exc, self.calls = exc, 0

    async def call_with_tool(self, req):
        self.calls += 1
        if self.calls == 1:
            raise self.exc
        return _answer()


async def _slept_and_sent(exc):
    slept: list[float] = []

    async def sleep(seconds):
        slept.append(seconds)

    leaf = _FailsOnceThenAnswers(exc)
    provider = CandidateRecoveryProvider(leaf, MemoryCheckpoint(), sleep=sleep)
    with pytest.raises(type(exc)):
        await provider.call_with_tool(request())
    return slept, leaf.calls


async def test_a_stated_pause_is_never_waited_out_to_buy_a_second_call():
    """Was: the stated pause is a floor for the retry's wait."""
    slept, sent = await _slept_and_sent(_StatedPause(7))
    assert (slept, sent) == ([], 1)


async def test_no_failure_sleeps_a_step_before_a_retry():
    """Was: the wait is jittered upward, never below the step."""
    slept, sent = await _slept_and_sent(TimeoutError("deadline"))
    assert (slept, sent) == ([], 1)


def test_the_recovery_uses_the_leaf_jitter_not_a_second_schedule():
    assert candidate_recovery._jittered is rate_limit_retry_provider._jittered
