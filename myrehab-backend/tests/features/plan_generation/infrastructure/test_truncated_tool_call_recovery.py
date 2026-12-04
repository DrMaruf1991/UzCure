"""A truncated tool call must reach the truncation recovery, not become a 500.

THE DEFECT THIS PINS
--------------------
DeepSeek failed every plan generation in a live head-to-head on 2026-07-26:

    LLM_UPSTREAM_ERROR
      <- RuntimeError: OpenAI tool_call arguments not valid JSON:
         Unterminated string starting at line 1 column 18419 (char 18418)

The model emitted a tool call whose JSON arguments stop mid-string — the
signature of hitting an output ceiling on a ~15-18k-token plan.

The recovery for exactly this ALREADY EXISTS. `use_case` checks
`response.truncated` and retries with a raised output budget
(`_note_recovery("output_truncated_budget_raised")`). It never ran, because
`_extract_tool_input` is called BEFORE the LLMResponse is constructed and raises
`RuntimeError` on unparseable arguments — so `truncated=(finish_reason ==
"length")` was never reached and the doctor got "The AI service is temporarily
unavailable" instead of a retry.

A fix that exists but cannot be reached is indistinguishable from no fix. These
tests pin that a truncated emission is REPORTED as truncated rather than raised,
while a genuinely absent tool call still raises.
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.domain.errors import ToolCallMissingError
from app.features.plan_generation.infrastructure.openai_provider import (
    ToolArgumentsTruncated,
    _extract_tool_input,
)


class _Fn:
    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments


class _Call:
    def __init__(self, name, arguments):
        self.function = _Fn(name, arguments)


class _Msg:
    def __init__(self, calls, content=""):
        self.tool_calls = calls
        self.content = content


# The real shape DeepSeek returned: a long, valid prefix that simply stops.
TRUNCATED_ARGS = (
    '{"verdict":"proceed","phases":[{"phase_name":"Ўткир ҳимоя","exercises":[{"name":"Тизза букиш'
)


def test_a_truncated_tool_call_raises_the_truncation_signal_not_a_generic_error():
    """THE FIX. RuntimeError was terminal; ToolArgumentsTruncated is recoverable."""
    msg = _Msg([_Call("emit_plan", TRUNCATED_ARGS)])

    with pytest.raises(ToolArgumentsTruncated):
        _extract_tool_input(msg, "emit_plan")


def test_the_truncation_signal_is_distinguishable_from_a_generic_failure():
    """`use_case` keys on truncation to raise the budget and retry. If this were
    a plain RuntimeError the retry could never be selected."""
    assert issubclass(ToolArgumentsTruncated, Exception)
    assert not issubclass(ToolArgumentsTruncated, KeyboardInterrupt)
    # It must NOT be a TimeoutError: the auto->forced cutover keys on that type,
    # and a truncation is not a timeout.
    assert not issubclass(ToolArgumentsTruncated, TimeoutError)


def test_a_complete_tool_call_still_parses():
    payload = {"verdict": "proceed", "phases": []}
    msg = _Msg([_Call("emit_plan", json.dumps(payload))])
    assert _extract_tool_input(msg, "emit_plan") == payload


def test_a_missing_tool_call_raises_typed_domain_error_not_unexpected_runtime_error():
    """Absent is not truncated. Treating it as truncated would send the model
    into a budget-raising retry loop for a fault more budget cannot fix."""
    msg = _Msg([])
    with pytest.raises(ToolCallMissingError) as exc:
        _extract_tool_input(msg, "emit_plan")
    assert not isinstance(exc.value, ToolArgumentsTruncated)


def test_arguments_that_decode_to_a_non_dict_still_raise_plainly():
    msg = _Msg([_Call("emit_plan", '"just a string"')])
    with pytest.raises(RuntimeError) as exc:
        _extract_tool_input(msg, "emit_plan")
    assert not isinstance(exc.value, ToolArgumentsTruncated)


def test_empty_arguments_are_not_reported_as_truncated():
    """An empty emission is a different fault: there is nothing to have cut off."""
    msg = _Msg([_Call("emit_plan", "")])
    with pytest.raises(RuntimeError) as exc:
        _extract_tool_input(msg, "emit_plan")
    assert not isinstance(exc.value, ToolArgumentsTruncated)


def test_the_provider_reserves_reasoning_headroom_without_a_destructive_restart():
    """Responses includes hidden reasoning in its output limit.

    The adapter must reserve that headroom before the request and fail over on
    exhaustion.  Reissuing the same clinical request discards completed work and
    can consume the whole shared deadline before a fallback is attempted.
    """
    import inspect

    from app.features.plan_generation.infrastructure import openai_provider

    # call_with_tool wraps every request in an observation and delegates the
    # request itself to _call_with_observation (since f0dd92a1), which since
    # the degeneration watchdog consumes the call through _stream_response.
    cls = openai_provider.OpenAILLMProvider
    src = (
        inspect.getsource(cls.call_with_tool)
        + inspect.getsource(cls._call_with_observation)
        + inspect.getsource(cls._stream_response)
    )
    assert "_responses_total_output_budget(req.max_output_tokens)" in src
    assert '_responses_incomplete_reason(response)' in src
    assert "while True" not in src
    assert "responses.create" in src
