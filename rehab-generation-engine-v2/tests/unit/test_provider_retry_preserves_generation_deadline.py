"""A provider 429 ends the layer typed, inside the generation deadline, with no second call.

Was: a provider 429 retry spends the same generation clock, never a fresh
timeout. EXACTLY THREE PAID CALLS (owner, 2026-10-09): the rate-limited request
is the stage's one call. It is dispatched bound to what remains of the one
generation clock, its 429 surfaces at once as the typed cause, and nothing
sleeps or re-dispatches, wherever in the clock it happened.
"""

import asyncio
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import dispatch_budget as budget
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.infrastructure import rate_limit_retry_provider as retry


class Limited(Exception):
    status_code = 429
    response = SimpleNamespace(headers={"retry-after": "20"})


@pytest.mark.parametrize("dispatched_at", [0, 120, 140, 150])
def test_a_429_ends_the_layer_typed_inside_the_generation_deadline(monkeypatch, dispatched_at):
    now = [float(dispatched_at)]
    requests = []
    sleeps = []
    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr(retry, "time", clock)
    monkeypatch.setattr(budget, "time", clock)

    class Provider:
        async def call_with_tool(self, request):
            requests.append((now[0], request.deadline_s))
            now[0] += 5
            raise Limited("429 rate limit exceeded")

    async def sleep(delay):
        sleeps.append(delay)
        now[0] += delay

    req = LLMRequest(
        system=[],
        user_message="synthetic",
        tool_schema={},
        tool_name="test",
        deadline_s=175,
        generation_deadline_monotonic=180,
        job_deadline_monotonic=600,
    )
    with pytest.raises(Limited):
        asyncio.run(retry.RateLimitRetryLLMProvider(Provider(), sleep=sleep).call_with_tool(req))
    [(sent_at, deadline_s)] = requests
    # Bound to what remained of the one clock (less the finalisation reserve).
    assert sent_at + deadline_s <= 180 - budget.GENERATION_FINALIZATION_RESERVE_SECONDS
    assert sleeps == [], "nothing waited to buy a second request"
