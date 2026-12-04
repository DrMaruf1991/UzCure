"""A08-3: the app replay provider is an honest call-count witness.

`ScriptedLLMProvider` served the LAST recorded call of a stage forever
(`bucket.pop(0) if len(bucket) > 1 else bucket[0]`), so a pipeline that made one
call more than the recording held was answered instead of refused, and an
offline "exactly three logical calls" proof could not fail. It also replayed a
recorded `provider_error` (a 429, a 5xx, a connection drop) as
`ToolCallMissingError` - the malformed-output class - and a `truncated` call as
the same class without its `LLM_TRUNCATED` code, so recovery code under replay
took the branch for a different failure than the one recorded.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.features.plan_generation.domain.errors import ToolCallMissingError
from app.features.plan_generation.infrastructure import replay_provider
from app.features.plan_generation.infrastructure.replay_provider import (
    ReplayMiss,
    ScriptedLLMProvider,
)
from app.services.llm_error_classifier import ProviderFailureKind, classify_provider_failure


def _req(stage):
    return SimpleNamespace(
        generation_stage=stage, system=[], user_message="{}", tool_schema={}, tool_name="t"
    )


def _call(stage, outcome="completed", **extra):
    return {
        "stage": stage,
        "prompt_sha": "*",
        "outcome": outcome,
        "response_json": {"ok": True} if outcome == "completed" else None,
        "input_tokens": 10,
        "output_tokens": 5,
        "estimated_cost_usd": 0.01,
        **extra,
    }


def test_a_call_beyond_the_recording_is_refused_not_answered():
    provider = ScriptedLLMProvider([_call("assess_patient_context")])
    asyncio.run(provider.call_with_tool(_req("assess_patient_context")))
    with pytest.raises(ReplayMiss) as caught:
        asyncio.run(provider.call_with_tool(_req("assess_patient_context")))
    assert type(caught.value).__name__ == "ReplayExhausted"
    assert issubclass(replay_provider.ReplayExhausted, ReplayMiss)


def test_every_recorded_call_is_served_once_in_order():
    provider = ScriptedLLMProvider(
        [
            _call("verify_complete_artifact", response_json={"n": 1}),
            _call("verify_complete_artifact", response_json={"n": 2}),
        ]
    )
    first = asyncio.run(provider.call_with_tool(_req("verify_complete_artifact")))
    second = asyncio.run(provider.call_with_tool(_req("verify_complete_artifact")))
    assert (first.tool_input, second.tool_input) == ({"n": 1}, {"n": 2})


@pytest.mark.parametrize(
    "error_class,kind",
    [
        ("RateLimitError", ProviderFailureKind.TRANSIENT_UNAVAILABLE),
        ("InternalServerError", ProviderFailureKind.TRANSIENT_UNAVAILABLE),
        ("APIConnectionError", ProviderFailureKind.TRANSIENT_UNAVAILABLE),
        ("NotFoundError", ProviderFailureKind.CAPABILITY_UNAVAILABLE),
    ],
)
def test_a_recorded_provider_error_replays_as_that_provider_failure(error_class, kind):
    provider = ScriptedLLMProvider(
        [_call("author_grounded_rehabilitation_plan", "provider_error", error_class=error_class)]
    )
    with pytest.raises(Exception) as caught:
        asyncio.run(provider.call_with_tool(_req("author_grounded_rehabilitation_plan")))
    assert not isinstance(caught.value, ToolCallMissingError)
    assert type(caught.value).__name__ == error_class
    assert classify_provider_failure(caught.value).kind is kind
    assert caught.value.usage["estimated_cost_usd"] == 0.01


def test_a_recorded_truncation_replays_with_its_own_code():
    provider = ScriptedLLMProvider([_call("assess_patient_context", "truncated")])
    with pytest.raises(ToolCallMissingError) as caught:
        asyncio.run(provider.call_with_tool(_req("assess_patient_context")))
    assert caught.value.code == "LLM_TRUNCATED"
