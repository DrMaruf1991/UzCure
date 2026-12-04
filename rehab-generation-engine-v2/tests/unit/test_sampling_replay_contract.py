"""Reproduce recorded outputs without claiming deterministic new provider sampling."""

from copy import deepcopy
from dataclasses import replace
import inspect
import pytest
from openai.resources.responses import AsyncResponses
from app.features.plan_generation.application.call_ledger import prompt_sha
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.infrastructure.replay_provider import (
    ScriptedLLMProvider,
    ReplayMiss,
)


def request():
    return LLMRequest(
        system=[{"type": "text", "text": "Stable instructions"}],
        user_message='{"dose":"2.5 mg"}',
        tool_schema={"type": "object"},
        tool_name="verification",
        max_output_tokens=100,
        generation_stage="verify_complete_artifact",
    )


def test_pinned_responses_protocol_does_not_declare_a_seed_parameter():
    assert "seed" not in inspect.signature(AsyncResponses.create).parameters


async def test_recorded_answer_replays_exactly_and_changed_case_is_refused():
    req = request()
    receipt = {
        "stage": req.generation_stage,
        "prompt_sha": prompt_sha(req),
        "outcome": "completed",
        "response_json": {"verdict": "UNSUPPORTED", "path": "dose"},
    }
    first = await ScriptedLLMProvider([deepcopy(receipt)]).call_with_tool(req)
    second = await ScriptedLLMProvider([deepcopy(receipt)]).call_with_tool(req)
    assert first.tool_input == second.tool_input == receipt["response_json"]
    with pytest.raises(ReplayMiss):
        await ScriptedLLMProvider([deepcopy(receipt)]).call_with_tool(
            replace(req, user_message='{"dose":"25 mg"}')
        )
