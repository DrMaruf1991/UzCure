"""C2 / §3.3 under the three-call contract: a failed layer makes no second call.

Was: one technical retry per layer, on the same routing tier, whatever failed.
EXACTLY THREE PAID CALLS (owner, 2026-10-09): no retry of any kind - not on the
same tier, not after a timeout, a truncation or a schema-invalid answer. The
failed request is its stage's one call; it surfaces typed, its checkpoint says
it failed, and neither a concurrent sibling nor a resumed worker buys the stage
again. The tier is never escalated because nothing is re-sent at all.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.features.plan_generation.application.candidate_recovery import (
    CandidateRecoveryError,
    CandidateRecoveryProvider,
    recovery_request,
)
from app.features.plan_generation.domain.errors import ToolCallMissingError
from tests.unit.test_candidate_durable_recovery import (
    MemoryCheckpoint,
    SequenceProvider,
    no_sleep,
    request,
    response,
)

FAILURES = [
    (replace(response(), tool_input={}), ToolCallMissingError, None),
    (ToolCallMissingError("ceiling", code="LLM_TRUNCATED"), ToolCallMissingError, "LLM_TRUNCATED"),
    (TimeoutError(), TimeoutError, None),
]
IDS = ["schema-invalid", "truncated", "timeout"]


@pytest.mark.parametrize("tier", ["economy", "balanced", "frontier"])
def test_recovery_request_never_changes_the_routing_tier(tier):
    assert recovery_request(replace(request(), routing_tier=tier), 1).routing_tier == tier


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,raised,code", FAILURES, ids=IDS)
async def test_a_failed_layer_makes_no_second_call_and_ends_typed(failure, raised, code):
    provider = SequenceProvider(failure, response())
    store = MemoryCheckpoint()
    with pytest.raises(raised) as caught:
        await CandidateRecoveryProvider(provider, store, sleep=no_sleep).call_with_tool(
            replace(request(), routing_tier="balanced")
        )
    if code:
        assert caught.value.code == code
    assert len(provider.requests) == 1, "the failed call was the stage's one call"
    assert provider.requests[0].routing_tier == "balanced"
    [record] = [e for k, e in store.entries.items() if k.startswith("llm:")]
    assert record["state"] == "failed" and record["attempts"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,raised,code", FAILURES, ids=IDS)
async def test_a_resumed_worker_does_not_buy_the_failed_layer_again(failure, raised, code):
    """The failure is durable: a new provider over the same checkpoint (a worker
    restart) refuses the stage before any dispatch, with a typed cause."""
    store = MemoryCheckpoint()
    first = SequenceProvider(failure)
    with pytest.raises(raised):
        await CandidateRecoveryProvider(first, store, sleep=no_sleep).call_with_tool(request())

    resumed = SequenceProvider(response())
    with pytest.raises(CandidateRecoveryError) as caught:
        await CandidateRecoveryProvider(resumed, store, sleep=no_sleep).call_with_tool(request())
    assert caught.value.code == CandidateRecoveryError.code
    assert resumed.requests == [], "nothing was dispatched on resume"
