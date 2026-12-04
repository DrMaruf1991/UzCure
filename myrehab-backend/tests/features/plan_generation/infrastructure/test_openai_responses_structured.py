from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.domain.errors import ToolCallMissingError
from app.features.plan_generation.application import context_estimator as _ce
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.openai_stream_fakes import respond


class _Responses:
    def __init__(self, response):
        self.response = response if isinstance(response, list) else [response]
        self.kwargs = None
        self.calls = []

    async def create(self, **kwargs):
        self.kwargs = kwargs
        self.calls.append(kwargs)
        return respond(kwargs, self.response.pop(0))


class _ForbiddenChat:
    class _Completions:
        async def create(self, **kwargs):
            raise AssertionError("GPT-5.5 structured generation must use Responses API")

    completions = _Completions()


class _Client:
    def __init__(self, response):
        self.responses = _Responses(response)
        self.chat = _ForbiddenChat()


def _response(payload: dict):
    return SimpleNamespace(
        model="gpt-5.5-2026-04-23",
        status="completed",
        incomplete_details=None,
        output_text=json.dumps(payload),
        usage=SimpleNamespace(
            input_tokens=3594,
            output_tokens=4639,
            input_tokens_details=SimpleNamespace(cached_tokens=1024),
            output_tokens_details=SimpleNamespace(reasoning_tokens=516),
        ),
    )


def _incomplete_response():
    return SimpleNamespace(
        model="gpt-5.5-2026-04-23",
        status="incomplete",
        incomplete_details=SimpleNamespace(reason="max_output_tokens"),
        output_text="",
        usage=SimpleNamespace(
            input_tokens=3594,
            output_tokens=8192,
            input_tokens_details=SimpleNamespace(cached_tokens=0),
            output_tokens_details=SimpleNamespace(reasoning_tokens=8192),
        ),
    )


def _request() -> LLMRequest:
    return LLMRequest(
        system=[{"type": "text", "text": "clinical system"}],
        user_message="complete case",
        tool_schema={
            "type": "object",
            "properties": {
                "required_value": {"type": "string"},
                "defaulted_list": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                },
            },
            "required": ["required_value"],
        },
        tool_name="submit_clinical_safety_interpretation",
        max_output_tokens=8192,
        force_tool=True,
        thinking_effort="high",
        routing_tier="balanced",
        generation_stage="clinical_interpretation",
        complexity_class="moderate",
    )


def _high_risk_interpretation_request() -> LLMRequest:
    request = _request()
    return LLMRequest(
        system=request.system,
        user_message=request.user_message,
        tool_schema=request.tool_schema,
        tool_name=request.tool_name,
        max_output_tokens=16384,
        force_tool=True,
        thinking_effort="high",
        routing_tier="frontier",
        generation_stage="clinical_interpretation",
        complexity_class="high",
    )


@pytest.mark.asyncio
async def test_gpt55_uses_responses_strict_schema_and_preserves_port_contract():
    client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
    provider = OpenAILLMProvider(client=client, model="gpt-5.5", api_key="test")

    result = await provider.call_with_tool(_request())

    sent = client.responses.kwargs
    assert sent is not None
    assert sent["store"] is False
    assert sent["model"] == "gpt-5.6-terra"
    assert sent["reasoning"] == {"effort": "high"}
    # The reasoning-inclusive ceiling is DERIVED from the stage's measured
    # reasoning share (G2), not from the old "visible x 2" assumption that
    # production disproved at 24,576 and 41,778 tokens.
    assert sent["max_output_tokens"] == _ce.output_ceiling_for(
        _request().max_output_tokens, _request().generation_stage, "gpt-5.6-terra"
    )
    assert sent["max_output_tokens"] >= _request().max_output_tokens
    assert sent["max_output_tokens"] <= _ce.WIRE_OUTPUT_CAP
    fmt = sent["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True
    assert fmt["schema"]["required"] == ["required_value", "defaulted_list"]
    assert fmt["schema"]["additionalProperties"] is False
    assert "default" not in fmt["schema"]["properties"]["defaulted_list"]
    assert result.tool_input == {"required_value": "ok", "defaulted_list": []}
    assert result.input_tokens == 3594 and result.output_tokens == 4639
    assert result.cache_read_tokens == 1024
    assert result.truncated is False


@pytest.mark.asyncio
async def test_output_budget_exhaustion_does_not_discard_work_with_a_restart():
    client = _Client(_incomplete_response())
    provider = OpenAILLMProvider(client=client, model="gpt-5.5", api_key="test")

    with pytest.raises(ToolCallMissingError, match="not discarded") as caught:
        await provider.call_with_tool(_request())
    assert caught.value.code == "LLM_TRUNCATED"

    assert [call["max_output_tokens"] for call in client.responses.calls] == [
        _ce.output_ceiling_for(_request().max_output_tokens, _request().generation_stage, "gpt-5.6-terra")
    ], "one call, at the derived ceiling; no identical restart"


@pytest.mark.asyncio
async def test_reasoning_headroom_is_reserved_before_high_risk_interpretation_starts():
    """Responses counts hidden reasoning inside its output-token limit.

    The live high-risk Uzbek Cyrillic case exhausted the application's 16,384
    output allowance with reasoning, then lost all completed work when the
    adapter restarted it at 32,768.  Reserve that protocol-specific reasoning
    headroom on the first request; actual-token billing means the ceiling is not
    a spend target.

    G1 (audit A-F7): the reserved headroom is visible*2, but the wire budget is
    now capped at `_WIRE_OUTPUT_CAP` (24576) - the 32768/65536 windows were the
    reasoning traps that killed jobs. A 16384 request therefore goes out at the
    cap, and still as ONE call.
    """
    from app.features.plan_generation.infrastructure.openai_provider import _WIRE_OUTPUT_CAP

    client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
    provider = OpenAILLMProvider(client=client, model="gpt-5.5", api_key="test")

    await provider.call_with_tool(_high_risk_interpretation_request())

    assert len(client.responses.calls) == 1
    assert client.responses.calls[0]["max_output_tokens"] == _WIRE_OUTPUT_CAP == 24576
