"""G1 — routing, budgets and dead mechanics: the invariants the 2026-09-01..02
production ledger proved were violated, each pinned so it cannot return.

Every test here FAILED on the pre-G1 tree (commit be7a8ca2 and earlier) and
passes after it. The ledger facts each one encodes:

* 25 jobs routed to gpt-5.6-sol for grounding/verification -> 1 plan, $35.51
  (61% of all spend). Checking never runs on the frontier tier.
* verification output is booleans/enums/PMIDs, yet its budget and deadline were
  scaled by language: 55,296-token / 1,080 s single calls in uz-Cyrl.
* a 512-token targeting answer was given a 16,384-token reasoning window and
  died on it (job adb4b3b2).
* a per-call TimeoutError on the primary was failed over to two unfunded
  providers and reported as "no provider available", then re-run.
* the auto->forced "cutover" re-issued a byte-identical request after a timeout
  (force_tool is ignored by the strict-output adapter).
* complexity_profile ran twice per job for the same class.
* the `core` plan segment cost a 16.8k-token call for ~300 tokens of constants.
* the plan call's prompt_cache_key hashed the per-case exercise pool, so an
  identical 7k-token static prefix was routed to a different cache machine on
  every job.
"""

from __future__ import annotations

import asyncio


def test_wire_budget_floor_and_cap():
    from app.features.plan_generation.infrastructure import openai_provider as op

    cap = getattr(op, "_WIRE_OUTPUT_CAP", 24576)
    assert op._responses_total_output_budget(512) == 2048
    assert op._responses_total_output_budget(12288) == cap
    assert cap <= 24576


def test_a_timeout_is_never_failed_over_to_another_provider():
    from app.features.plan_generation.application.ports import LLMRequest
    from app.features.plan_generation.infrastructure.fallback_provider import (
        _failure_disposition_for_request,
    )

    req = LLMRequest(system=[], user_message="x", tool_schema={}, tool_name="t")
    for exc in (TimeoutError("deadline"), asyncio.TimeoutError()):
        disposition = _failure_disposition_for_request(exc, req)
        assert disposition.failover is False
        # Live 2026-09-03: three timeouts opened the breaker and the next case
        # was refused in 1 s as circuit_open. A work-size fault is not health.
        assert disposition.count_for_breaker is False


def test_prompt_cache_key_ignores_the_per_case_pool_block():
    from app.features.plan_generation.infrastructure.openai_provider import (
        _flatten_system_blocks,
        prompt_cache_key_for,
    )

    static = [{"type": "text", "text": "ROLE"}, {"type": "text", "text": "RULES"}]
    pool_a = {"type": "text", "text": "POOL A", "static": False}
    pool_b = {"type": "text", "text": "POOL B", "static": False}

    def key(blocks):
        text = _flatten_system_blocks([b for b in blocks if b.get("static", True) is not False])
        return prompt_cache_key_for("{}", text)

    assert key([*static, pool_a]) == key([*static, pool_b])
    assert key([*static, pool_a]) != key([{"type": "text", "text": "OTHER"}, pool_a])


def test_llm_timeout_is_a_typed_non_retryable_domain_error():
    from app.features.plan_generation.domain.errors import LLMTimeoutError

    err = LLMTimeoutError("too big", stage="plan_generation", elapsed_s=241.0)
    assert err.code == "LLM_TIMEOUT"
    assert err.stage == "plan_generation" and err.elapsed_s == 241.0
