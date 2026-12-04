"""Gemini provider tests.

Mocks the google-genai client so we can verify request shape, schema
sanitisation, cost calculation, and function_call response unpacking
without hitting the API.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.features.plan_generation.application.ports import LLMProvider, LLMRequest
from app.features.plan_generation.infrastructure.gemini_provider import (
    GeminiLLMProvider,
    _GEMINI_PRICING,
    _estimate_cost,
    _extract_tool_input,
    _flatten_system_blocks,
    _strip_unsupported_schema,
)


# ──────────────────────────────────────────────────────────────────────────
# Protocol conformance
# ──────────────────────────────────────────────────────────────────────────


def test_provider_implements_llm_protocol():
    p = GeminiLLMProvider(api_key="x", model="gemini-2.5-flash")
    assert isinstance(p, LLMProvider)


def test_constructor_rejects_missing_key():
    with pytest.raises(RuntimeError, match="api_key"):
        GeminiLLMProvider(api_key="", model="gemini-2.5-flash")


def test_constructor_rejects_missing_model():
    with pytest.raises(RuntimeError, match="model"):
        GeminiLLMProvider(api_key="x", model="")


# ──────────────────────────────────────────────────────────────────────────
# Cost table
# ──────────────────────────────────────────────────────────────────────────


def test_pricing_table_includes_required_models():
    required = {"gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"}
    assert required.issubset(_GEMINI_PRICING.keys())


@pytest.mark.parametrize(
    "model,in_tok,out_tok,expected_min,expected_max",
    [
        # 2.5 flash: in $0.30/M, out $2.50/M  → 1M+1M = 2.80
        ("gemini-2.5-flash", 1_000_000, 1_000_000, 2.79, 2.81),
        # 2.5 pro: in $1.25/M, out $10/M → 1M+1M = 11.25
        ("gemini-2.5-pro", 1_000_000, 1_000_000, 11.24, 11.26),
        # 2.0 flash: in $0.10/M, out $0.40/M → 1M+1M = 0.50
        ("gemini-2.0-flash", 1_000_000, 1_000_000, 0.49, 0.51),
        # Unknown model falls back to default 2.5-flash rate
        ("gemini-future", 1_000_000, 1_000_000, 2.79, 2.81),
    ],
)
def test_estimate_cost(model, in_tok, out_tok, expected_min, expected_max):
    cost = _estimate_cost(model, in_tok, out_tok)
    assert expected_min <= cost <= expected_max


# ──────────────────────────────────────────────────────────────────────────
# Schema sanitisation
# ──────────────────────────────────────────────────────────────────────────


def test_strip_unsupported_schema_removes_disallowed_keys():
    raw = {
        "type": "object",
        "$schema": "http://json-schema.org/draft-07/schema#",
        "additionalProperties": False,
        "properties": {
            "phases": {
                "type": "array",
                "default": [],
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"phase_number": {"type": "integer"}},
                },
            },
        },
        "required": ["phases"],
    }
    cleaned = _strip_unsupported_schema(raw)
    assert "$schema" not in cleaned
    assert "additionalProperties" not in cleaned
    assert "default" not in cleaned["properties"]["phases"]
    assert "additionalProperties" not in cleaned["properties"]["phases"]["items"]

    # Types are TRANSLATED, not passed through. This assertion previously read
    # `== "object"`, which pinned the defect that kept Gemini from ever serving a
    # call: FunctionDeclaration rejects lowercase JSON-Schema type names
    # ("Input should be 'TYPE_...'"). Dropping unsupported keys was never enough.
    assert cleaned["type"] == "OBJECT"
    assert cleaned["properties"]["phases"]["type"] == "ARRAY"
    assert cleaned["properties"]["phases"]["items"]["properties"]["phase_number"]["type"] == (
        "INTEGER"
    )
    # Structure preserved (types translated — see the note above)
    assert cleaned["required"] == ["phases"]


def test_flatten_system_blocks_concats_text_only():
    blocks = [
        {"type": "text", "text": "first"},
        {"type": "text"},  # no text → skipped
        {"text": "second"},
        "string-not-dict",  # not a dict → skipped
    ]
    assert _flatten_system_blocks(blocks) == "first\n\nsecond"


# ──────────────────────────────────────────────────────────────────────────
# Function-call extraction
# ──────────────────────────────────────────────────────────────────────────


def _fake_response(*, fn_name: str, args: dict):
    return SimpleNamespace(
        candidates=[
            SimpleNamespace(
                content=SimpleNamespace(
                    parts=[SimpleNamespace(function_call=SimpleNamespace(name=fn_name, args=args))]
                )
            )
        ]
    )


def test_extract_tool_input_unwraps_plan_key():
    resp = _fake_response(fn_name="submit_plan", args={"plan": {"phases": [1, 2]}})
    out = _extract_tool_input(resp, "submit_plan")
    assert out == {"phases": [1, 2]}


def test_extract_tool_input_returns_args_when_already_flat():
    resp = _fake_response(fn_name="submit_plan", args={"phases": [], "diagnosis": "X"})
    out = _extract_tool_input(resp, "submit_plan")
    assert out == {"phases": [], "diagnosis": "X"}


def test_extract_tool_input_raises_when_no_call():
    resp = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[]))])
    with pytest.raises(RuntimeError, match="function_call"):
        _extract_tool_input(resp, "submit_plan")


def test_extract_tool_input_raises_on_wrong_name():
    resp = _fake_response(fn_name="other_tool", args={"x": 1})
    with pytest.raises(RuntimeError):
        _extract_tool_input(resp, "submit_plan")


# ──────────────────────────────────────────────────────────────────────────
# call_with_tool — happy path with mocked client
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_call_with_tool_returns_llm_response():
    fake_response = SimpleNamespace(
        candidates=[
            SimpleNamespace(
                content=SimpleNamespace(
                    parts=[
                        SimpleNamespace(
                            function_call=SimpleNamespace(
                                name="submit_plan",
                                args={"plan": {"phases": [{"phase_number": 1}]}},
                            )
                        )
                    ]
                )
            )
        ],
        usage_metadata=SimpleNamespace(prompt_token_count=500, candidates_token_count=2000),
        text="",
    )

    fake_client = MagicMock()
    fake_client.aio = MagicMock()
    fake_client.aio.models = MagicMock()
    fake_client.aio.models.generate_content = AsyncMock(return_value=fake_response)

    provider = GeminiLLMProvider(api_key="test-key", model="gemini-2.5-flash", client=fake_client)

    req = LLMRequest(
        system=[{"type": "text", "text": "you are a clinician"}],
        user_message="generate plan for patient",
        tool_schema={"type": "object", "properties": {"phases": {"type": "array"}}},
        tool_name="submit_plan",
        max_output_tokens=2048,
        temperature=0.0,
    )

    resp = await provider.call_with_tool(req)
    assert resp.tool_input == {"phases": [{"phase_number": 1}]}
    assert resp.input_tokens == 500
    assert resp.output_tokens == 2000
    assert resp.model == "gemini-2.5-flash"
    assert resp.cache_read_tokens == 0
    assert resp.cache_creation_tokens == 0
    assert resp.estimated_cost_usd > 0
    fake_client.aio.models.generate_content.assert_awaited_once()
