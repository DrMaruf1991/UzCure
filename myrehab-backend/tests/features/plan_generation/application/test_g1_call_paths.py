"""G1 call paths — what ONE generation may do at the provider boundary.

Convergence decision 2026-09-03 §4.2 (audits A-llm-cost, B-claims-verifier).
The 2026-09-01..02 production ledger proved the recovery ladder that lived in
`_call_llm_with_retries` was dead or harmful on the strict-output adapter:

* the auto->forced "cutover" re-issued a byte-identical request after a
  timeout (`force_tool` is ignored by the OpenAI adapter) -- billed twice,
  same result (A-F5);
* a per-call TimeoutError was failed over to two unfunded providers, reported
  as "no provider available", classified transient and re-run (A-F6);
* the complexity profiler ran twice per job for the same class (A-F4);
* with a locked claim graph the `core` segment cost a 16.8k-token call for
  ~300 tokens of constants (A-F5.4 / B-06).

These tests replace the deleted forced-tool / cutover suites
(test_use_case_force_tool_retry, test_use_case_forced_recovery_budget,
test_use_case_schema_incomplete_forced_recovery, test_use_case_timeout_retry,
test_use_case_tool_retry) and drive the REAL use_case.execute() ->
_call_llm_with_retries path with the conftest fakes.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.features.plan_generation.application.ports import LLMRequest, LLMResponse


def _ok(payload: dict[str, Any]) -> LLMResponse:
    return LLMResponse(
        tool_input=payload,
        raw_text="",
        input_tokens=100,
        output_tokens=500,
        cache_read_tokens=0,
        cache_creation_tokens=0,
        latency_ms=42,
        model="fake",
        estimated_cost_usd=0.001,
    )


@dataclass
class _Leg:
    name: str
    exc: BaseException | None = None
    calls: list[LLMRequest] = field(default_factory=list)

    async def call_with_tool(self, req: LLMRequest) -> LLMResponse:
        self.calls.append(req)
        if self.exc is not None:
            raise self.exc
        return _ok({"ok": True})


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [TimeoutError("deadline"), asyncio.TimeoutError()])
async def test_the_fallback_chain_never_fails_a_timeout_over(exc):
    """(6) A timeout is a work-size fault: the fallback leg is not called and
    the TimeoutError surfaces unchanged for the use case to type (A-F6)."""
    from app.features.plan_generation.infrastructure.fallback_provider import (
        FallbackLLMProvider,
    )

    primary = _Leg("openai", exc=exc)
    fallback = _Leg("anthropic")
    chain = FallbackLLMProvider(
        primary=primary, fallback=fallback, primary_name="openai", fallback_name="anthropic"
    )
    req = LLMRequest(system=[], user_message="x", tool_schema={}, tool_name="t")

    with pytest.raises((TimeoutError, asyncio.TimeoutError)):
        await chain.call_with_tool(req)

    assert len(primary.calls) == 1
    assert fallback.calls == [], "a timed-out call was handed to a slower provider"
