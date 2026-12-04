"""A provider429 retry spends the same generation clock, never a fresh timeout."""

import asyncio
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import dispatch_budget as budget
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.infrastructure import rate_limit_retry_provider as retry


class Limited(Exception):
    status_code = 429
    response = SimpleNamespace(headers={"retry-after": "20"})


@pytest.mark.parametrize(
    "first_elapsed,oversleep,expected_timeout",
    [(140, 0, 15), (0, 0, 155), (120, 0, 35), (150, 0, None), (140, 10, None)],
)
def test_each_retry_rebinds_to_remaining_generation_budget(
    monkeypatch, first_elapsed, oversleep, expected_timeout
):
    now = [0.0]
    requests = []
    sleeps = []
    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr(retry, "time", clock)
    monkeypatch.setattr(budget, "time", clock)

    class Provider:
        async def call_with_tool(self, request):
            requests.append((now[0], request.deadline_s))
            if len(requests) == 1:
                now[0] = first_elapsed
                raise Limited("429 rate limit exceeded")
            return "complete"

    async def sleep(delay):
        sleeps.append(delay)
        now[0] += delay + oversleep

    req = LLMRequest(
        system=[],
        user_message="synthetic",
        tool_schema={},
        tool_name="test",
        deadline_s=175,
        generation_deadline_monotonic=180,
        job_deadline_monotonic=600,
    )
    call = retry.RateLimitRetryLLMProvider(Provider(), sleep=sleep).call_with_tool(req)
    if expected_timeout is None:
        with pytest.raises(budget.GenerationDeadlineReached):
            asyncio.run(call)
        assert len(requests) == 1
        if first_elapsed == 150:
            assert sleeps == []
    else:
        assert asyncio.run(call) == "complete"
        assert requests[-1][1] == expected_timeout
        assert requests[-1][0] + requests[-1][1] <= 175
