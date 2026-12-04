"""Anthropic provider tests (Steps 56 + 57).

Mocks the Anthropic SDK client so we can verify request shape, thinking
mode, cost calculation, and response unpacking without hitting the API.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.infrastructure.anthropic_provider import (
    AnthropicLLMProvider,
    _COST_TABLE,
    _estimate_cost,
    _extract_tool_input,
)

# Any forced tool name; the provider must echo whatever it is given.
OUTPUT_TOOL_NAME = "submit_plan"


# ──────────────────────────────────────────────────────────────────────────
# Cost table (Step 57)
# ──────────────────────────────────────────────────────────────────────────


def test_cost_table_includes_required_models():
    required = {
        "claude-opus-4-7",
        "claude-sonnet-4-6",
        "claude-haiku-4-5-20251001",
    }
    assert required.issubset(_COST_TABLE.keys())


@pytest.mark.parametrize(
    "model,in_tok,out_tok,expected_min,expected_max",
    [
        # Opus 4.7: in $15/M, out $75/M
        ("claude-opus-4-7", 1_000_000, 0, 4.99, 5.01),
        ("claude-opus-4-7", 0, 1_000_000, 24.99, 25.01),
        # Sonnet 4.6: in $3/M, out $15/M
        ("claude-sonnet-4-6", 1_000_000, 0, 2.99, 3.01),
        ("claude-sonnet-4-6", 0, 1_000_000, 14.99, 15.01),
        # Haiku 4.5
        ("claude-haiku-4-5-20251001", 1_000_000, 0, 0.79, 0.81),
    ],
)
def test_estimate_cost_per_model(model, in_tok, out_tok, expected_min, expected_max):
    cost = _estimate_cost(model, in_tok, out_tok, 0, 0)
    assert expected_min <= cost <= expected_max


def test_estimate_cost_includes_cache_components():
    """Cache write costs more than read; estimate sums all four components."""
    # Sonnet 4.6: cache_write 3.75/M, cache_read 0.30/M
    cost_with_cache = _estimate_cost("claude-sonnet-4-6", 0, 0, 1_000_000, 1_000_000)
    expected = 3.75 + 0.30
    assert abs(cost_with_cache - expected) < 0.01


def test_unknown_model_falls_back_to_opus_pricing():
    cost = _estimate_cost("claude-future-model", 1_000_000, 0, 0, 0)
    assert 4.99 <= cost <= 5.01  # Opus default ($5/$25, verified 2026)


# ──────────────────────────────────────────────────────────────────────────
# Provider request shape (Step 56)
# ──────────────────────────────────────────────────────────────────────────


def _mock_message(tool_input: dict, in_tok: int = 100, out_tok: int = 200):
    tool_block = SimpleNamespace(type="tool_use", name=OUTPUT_TOOL_NAME, input=tool_input)
    text_block = SimpleNamespace(type="text", text="")
    return SimpleNamespace(
        content=[tool_block, text_block],
        usage=SimpleNamespace(
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        ),
        stop_reason="tool_use",
    )


def _build_mock_client(message):
    captured: dict = {}

    @asynccontextmanager
    async def _stream(**kwargs):
        captured.update(kwargs)

        async def _final():
            return message

        yield SimpleNamespace(get_final_message=_final)

    client = MagicMock()
    client.messages.stream = _stream
    return client, captured


@pytest.mark.asyncio
async def test_provider_sends_streaming_tool_use_request(monkeypatch):
    # Disable thinking so tool_choice forces the specific tool (otherwise
    # Anthropic requires `tool_choice: any` when thinking is on).
    monkeypatch.setenv("PLAN_V2_THINKING_ENABLED", "false")
    from app.features.plan_generation.settings import get_plan_v2_settings

    get_plan_v2_settings.cache_clear()

    msg = _mock_message({"phases": [], "ok": True})
    client, captured = _build_mock_client(msg)

    provider = AnthropicLLMProvider(client=client, model="claude-sonnet-4-6")
    req = LLMRequest(
        system=[
            {
                "type": "text",
                "text": "system role",
                "cache_control": {"type": "ephemeral"},
            }
        ],
        user_message="case payload",
        tool_schema={"type": "object"},
        tool_name=OUTPUT_TOOL_NAME,
        max_output_tokens=4096,
    )

    res = await provider.call_with_tool(req)

    assert captured["model"] == "claude-sonnet-4-6"
    assert captured["max_tokens"] == 4096
    assert captured["tool_choice"] == {"type": "tool", "name": OUTPUT_TOOL_NAME}
    assert "temperature" not in captured  # deprecated for Opus 4.7+
    assert res.tool_input == {"phases": [], "ok": True}
    assert res.input_tokens == 100
    assert res.output_tokens == 200


@pytest.mark.asyncio
async def test_provider_uses_auto_tool_choice_when_thinking_on(monkeypatch):
    monkeypatch.setenv("PLAN_V2_THINKING_ENABLED", "true")
    from app.features.plan_generation.settings import get_plan_v2_settings

    get_plan_v2_settings.cache_clear()

    msg = _mock_message({"phases": []})
    client, captured = _build_mock_client(msg)

    provider = AnthropicLLMProvider(client=client, model="claude-opus-4-7")
    req = LLMRequest(
        system=[],
        user_message="x",
        tool_schema={"type": "object"},
        tool_name=OUTPUT_TOOL_NAME,
    )
    await provider.call_with_tool(req)

    # With thinking on, tool_choice MUST be "auto" (Anthropic: both "tool"
    # and "any" count as forcing, both incompatible with thinking).
    assert captured["tool_choice"] == {"type": "auto"}
    # Opus 4.7+ thinking API: type=adaptive + output_config.effort.
    assert captured.get("thinking", {}).get("type") == "adaptive"


@pytest.mark.asyncio
async def test_provider_includes_thinking_when_enabled(monkeypatch):
    monkeypatch.setenv("PLAN_V2_THINKING_ENABLED", "true")
    monkeypatch.setenv("PLAN_V2_THINKING_BUDGET_TOKENS", "8192")
    from app.features.plan_generation.settings import get_plan_v2_settings

    get_plan_v2_settings.cache_clear()
    msg = _mock_message({"phases": []})
    client, captured = _build_mock_client(msg)

    provider = AnthropicLLMProvider(client=client, model="claude-opus-4-7")
    req = LLMRequest(
        system=[],
        user_message="x",
        tool_schema={"type": "object"},
        tool_name=OUTPUT_TOOL_NAME,
    )
    await provider.call_with_tool(req)

    # Opus 4.7+ uses `thinking.type=adaptive` + `output_config.effort`.
    assert captured.get("thinking") == {"type": "adaptive"}
    assert captured.get("output_config", {}).get("effort") in {"low", "medium", "high"}


@pytest.mark.asyncio
async def test_provider_skips_thinking_when_disabled(monkeypatch):
    monkeypatch.setenv("PLAN_V2_THINKING_ENABLED", "false")
    from app.features.plan_generation.settings import get_plan_v2_settings

    get_plan_v2_settings.cache_clear()
    msg = _mock_message({"phases": []})
    client, captured = _build_mock_client(msg)

    provider = AnthropicLLMProvider(client=client, model="claude-opus-4-7")
    req = LLMRequest(
        system=[],
        user_message="x",
        tool_schema={"type": "object"},
        tool_name=OUTPUT_TOOL_NAME,
    )
    await provider.call_with_tool(req)

    assert "thinking" not in captured


@pytest.mark.asyncio
async def test_provider_raises_when_no_tool_use_block():
    """If the model response has no tool_use block, provider raises the distinct
    ToolCallMissingError (so the use case can recover with a forced-tool retry)."""
    from app.features.plan_generation.domain.errors import ToolCallMissingError

    msg = SimpleNamespace(
        content=[SimpleNamespace(type="text", text="oops")],
        usage=SimpleNamespace(
            input_tokens=10,
            output_tokens=10,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        ),
        stop_reason="end_turn",
    )
    client, _ = _build_mock_client(msg)
    provider = AnthropicLLMProvider(client=client, model="claude-sonnet-4-6")
    req = LLMRequest(
        system=[],
        user_message="x",
        tool_schema={"type": "object"},
        tool_name=OUTPUT_TOOL_NAME,
    )
    with pytest.raises(ToolCallMissingError):
        await provider.call_with_tool(req)


@pytest.mark.asyncio
async def test_force_tool_disables_thinking_and_forces_choice(monkeypatch):
    """force_tool=True must force tool_choice AND disable thinking, even when
    PLAN_V2_THINKING_ENABLED is on — the API rejects a forced tool while thinking."""
    monkeypatch.setenv("PLAN_V2_THINKING_ENABLED", "true")
    from app.features.plan_generation.settings import get_plan_v2_settings

    get_plan_v2_settings.cache_clear()
    msg = _mock_message({"phases": []})
    client, captured = _build_mock_client(msg)

    provider = AnthropicLLMProvider(client=client, model="claude-opus-4-7")
    req = LLMRequest(
        system=[],
        user_message="x",
        tool_schema={"type": "object"},
        tool_name=OUTPUT_TOOL_NAME,
        force_tool=True,
    )
    await provider.call_with_tool(req)

    # Forced tool choice, and NO thinking config (mutually exclusive per the API).
    assert captured["tool_choice"] == {"type": "tool", "name": OUTPUT_TOOL_NAME}
    assert "thinking" not in captured
    assert "output_config" not in captured


@pytest.mark.asyncio
async def test_force_tool_false_keeps_thinking_auto(monkeypatch):
    """force_tool=False (default) with thinking on keeps tool_choice=auto + thinking —
    the normal production path is unchanged."""
    monkeypatch.setenv("PLAN_V2_THINKING_ENABLED", "true")
    from app.features.plan_generation.settings import get_plan_v2_settings

    get_plan_v2_settings.cache_clear()
    msg = _mock_message({"phases": []})
    client, captured = _build_mock_client(msg)

    provider = AnthropicLLMProvider(client=client, model="claude-opus-4-7")
    req = LLMRequest(
        system=[],
        user_message="x",
        tool_schema={"type": "object"},
        tool_name=OUTPUT_TOOL_NAME,
        force_tool=False,
    )
    await provider.call_with_tool(req)

    assert captured["tool_choice"] == {"type": "auto"}
    assert captured.get("thinking", {}).get("type") == "adaptive"


@pytest.mark.asyncio
async def test_provider_enforces_real_per_call_deadline(monkeypatch):
    """The per-call wall-clock deadline (PLAN_V2_PROVIDER_TIMEOUT_SECONDS) is
    enforced by the provider via asyncio.wait_for — NOT the SDK client `timeout`,
    which on a STREAMING request is only a per-read socket timeout that the API's
    keep-alive pings reset. Without this a long/stalled generation runs unbounded
    to the worker's 540s job watchdog, which discards the whole job and returns
    nothing to the doctor. A run past the deadline surfaces as a (retryable)
    TimeoutError instead."""
    import asyncio as _asyncio

    monkeypatch.setenv("PLAN_V2_THINKING_ENABLED", "false")
    from app.features.plan_generation.settings import get_plan_v2_settings

    get_plan_v2_settings.cache_clear()

    @asynccontextmanager
    async def _slow_stream(**kwargs):
        async def _final():
            await _asyncio.sleep(1.0)  # far beyond the tiny deadline set below
            return _mock_message({"phases": []})

        yield SimpleNamespace(get_final_message=_final)

    client = MagicMock()
    client.messages.stream = _slow_stream
    provider = AnthropicLLMProvider(client=client, model="claude-opus-4-7")
    provider._call_deadline_s = 0.05  # sub-100ms deadline for a fast test

    req = LLMRequest(
        system=[],
        user_message="x",
        tool_schema={"type": "object"},
        tool_name=OUTPUT_TOOL_NAME,
    )
    with pytest.raises(TimeoutError):
        await provider.call_with_tool(req)


@pytest.mark.asyncio
async def test_per_request_grace_deadline_cannot_exceed_provider_ceiling(monkeypatch):
    """A per-request deadline (the auto-tool grace) overrides the provider default
    but is capped at it: the provider timeout is the hard per-call ceiling, so a
    misconfigured/larger grace can never widen a single call's budget."""
    import asyncio as _asyncio

    monkeypatch.setenv("PLAN_V2_THINKING_ENABLED", "false")
    from app.features.plan_generation.settings import get_plan_v2_settings

    get_plan_v2_settings.cache_clear()

    @asynccontextmanager
    async def _slow_stream(**kwargs):
        async def _final():
            await _asyncio.sleep(1.0)
            return _mock_message({"phases": []})

        yield SimpleNamespace(get_final_message=_final)

    client = MagicMock()
    client.messages.stream = _slow_stream
    provider = AnthropicLLMProvider(client=client, model="claude-opus-4-7")
    provider._call_deadline_s = 0.05  # hard ceiling well under the request grace

    req = LLMRequest(
        system=[],
        user_message="x",
        tool_schema={"type": "object"},
        tool_name=OUTPUT_TOOL_NAME,
        deadline_s=999.0,  # larger than the ceiling → must be clamped to 0.05
    )
    with pytest.raises(TimeoutError):
        await provider.call_with_tool(req)


@pytest.mark.parametrize(
    "wrapper_key",
    [
        "plan",
        "plan_object",
        "rehab_plan",
        "rehabilitation_plan",
        "rehabilitationPlan",
        "submit_plan",
        "data",
    ],
)
def test_extract_tool_input_unwraps_known_wrappers(wrapper_key):
    inner = {"plan_metadata": {}, "phases": []}
    msg = _mock_message({wrapper_key: inner})
    assert _extract_tool_input(msg, OUTPUT_TOOL_NAME) == inner


def test_extract_tool_input_returns_flat_payload_unchanged():
    flat = {"plan_metadata": {}, "phases": [], "diet_plan": {}}
    msg = _mock_message(flat)
    assert _extract_tool_input(msg, OUTPUT_TOOL_NAME) == flat
