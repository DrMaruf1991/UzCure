"""C2 / §3.3: one technical retry per layer, on the same routing tier, whatever
failed. Escalating to frontier bought a slower model for a capacity fault."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from app.features.plan_generation.application.candidate_recovery import (
    CandidateRecoveryError,
    CandidateRecoveryProvider,
    recovery_request,
)
from app.features.plan_generation.domain.errors import LLMUpstreamError, ToolCallMissingError
from tests.unit.test_candidate_durable_recovery import (
    MemoryCheckpoint,
    SequenceProvider,
    no_sleep,
    request,
    response,
)


@pytest.mark.parametrize("tier", ["economy", "balanced", "frontier"])
def test_recovery_request_never_changes_the_routing_tier(tier):
    assert recovery_request(replace(request(), routing_tier=tier), 1).routing_tier == tier


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        replace(response(), tool_input={}),
        ToolCallMissingError("ceiling", code="LLM_TRUNCATED"),
        TimeoutError(),
    ],
    ids=["schema-invalid", "truncated", "timeout"],
)
async def test_one_retry_on_the_same_tier_then_the_layer_fails(failure):
    provider = SequenceProvider(failure, failure, response())
    with pytest.raises((CandidateRecoveryError, ToolCallMissingError, TimeoutError)):
        await CandidateRecoveryProvider(
            provider, MemoryCheckpoint(), sleep=no_sleep
        ).call_with_tool(replace(request(), routing_tier="balanced"))
    assert len(provider.requests) == 2
    assert {req.routing_tier for req in provider.requests} == {"balanced"}


class _EachBatchFailsOnce:
    """The first answer to every distinct prompt is malformed; a retry is good."""

    def __init__(self):
        self.requests = []

    async def call_with_tool(self, req):
        self.requests.append(req)
        await asyncio.sleep(0)  # both batches are in flight before either fails
        seen = sum(r.user_message == req.user_message for r in self.requests)
        return replace(response(), tool_input={}) if seen == 1 else response()


def _verify_batch(n):
    return replace(
        request(),
        generation_stage="verify_complete_artifact",
        user_message=json.dumps({"claims": [n]}),
    )


@pytest.mark.asyncio
async def test_concurrent_verification_batches_share_the_layers_one_retry():
    """C2 counts retries per STAGE, not per prompt. Two verification batches run
    concurrently under different call keys; together they get one retry."""
    inner = _EachBatchFailsOnce()
    store = MemoryCheckpoint()
    provider = CandidateRecoveryProvider(inner, store, sleep=no_sleep)

    results = await asyncio.gather(
        *(provider.call_with_tool(_verify_batch(n)) for n in (1, 2)), return_exceptions=True
    )

    assert len(inner.requests) == 3, "two first attempts and exactly one retry"
    assert sum(isinstance(r, ToolCallMissingError) for r in results) == 1
    assert sum(getattr(r, "tool_input", None) == response().tool_input for r in results) == 1
    # The refusal is durable, so a resumed worker cannot buy that retry either.
    refused = [
        e for k, e in store.entries.items() if k.startswith("llm:") and e["state"] == "failed"
    ]
    assert [e.get("retry_refused") for e in refused] == [True]


@pytest.mark.asyncio
async def test_the_layers_one_retry_survives_a_worker_restart():
    """The stage's retry is claimed in the checkpoint, not only in memory: after a
    restart (a new provider over the same checkpoint) another batch of the layer
    that fails gets no second retry."""
    store = MemoryCheckpoint()
    first = SequenceProvider(replace(response(), tool_input={}), response())
    await CandidateRecoveryProvider(first, store, sleep=no_sleep).call_with_tool(_verify_batch(1))
    assert len(first.requests) == 2, "batch 1 spent the layer's retry"

    second = SequenceProvider(replace(response(), tool_input={}), response())
    with pytest.raises(ToolCallMissingError):
        await CandidateRecoveryProvider(second, store, sleep=no_sleep).call_with_tool(
            _verify_batch(2)
        )
    assert len(second.requests) == 1

    # Resumed again, the refused batch names why it stops: the stage's retry was
    # spent, not the transport-timeout budget.
    with pytest.raises(CandidateRecoveryError, match="technical retry of this layer"):
        await CandidateRecoveryProvider(second, store, sleep=no_sleep).call_with_tool(
            _verify_batch(2)
        )
    assert len(second.requests) == 1


@pytest.mark.asyncio
async def test_a_resumed_batch_cannot_buy_the_layers_second_retry():
    """A failed record without retry_refused resumes at its recovery attempt. That
    dispatch is a retry too, so it needs the stage's claim like any other."""
    store = MemoryCheckpoint()
    owner = SequenceProvider(replace(response(), tool_input={}), response())
    await CandidateRecoveryProvider(owner, store, sleep=no_sleep).call_with_tool(_verify_batch(1))

    resumed = SequenceProvider(LLMUpstreamError("provider chain exhausted"), response())
    with pytest.raises(LLMUpstreamError):  # not recoverable here, so no claim was tried
        await CandidateRecoveryProvider(resumed, store, sleep=no_sleep).call_with_tool(
            _verify_batch(2)
        )
    with pytest.raises(CandidateRecoveryError, match="technical retry of this layer"):
        await CandidateRecoveryProvider(resumed, store, sleep=no_sleep).call_with_tool(
            _verify_batch(2)
        )
    assert len(resumed.requests) == 1, "the resume bought no second retry of the stage"
