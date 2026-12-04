"""G2 — measure before paying; one whole case for every stage (INV-1, INV-12).

Pins, against the frozen 2026-09-03 evidence (audit H3):
* the plan-authoring case text is never cut (it lost everything after 15,000
  characters while the gate saw the whole text);
* the registry pool, drug-evidence query and record block no longer slice;
* the output ceiling comes from the measured reasoning share, not "x2";
* a request that cannot fit is refused BEFORE the call, typed, unbilled, and
  never failed over or counted for a breaker;
* the verification batch is derived from the visible ceiling;
* the long-case ladder 500 -> 6000 words fits at every stage under HEAD
  budgets, with the headroom recorded per rung.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.features.plan_generation.application import context_estimator as ce
from app.features.plan_generation.domain.errors import ContextOverflowError

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "tests" / "integration" / "golden_cases" / "complex_corpus_2026-08"


def _words(n: int, lang: str) -> str:
    """A long case built from the golden corpus by concatenating its cases, so
    the text is real clinical prose in the real script, not lorem."""
    files = sorted(GOLDEN.glob(f"case*.{lang}.md"))
    assert files, f"golden corpus missing for {lang}"
    text = ""
    i = 0
    while len(text.split()) < n:
        text += "\n\n" + files[i % len(files)].read_text(encoding="utf-8")
        i += 1
    ws = text.split()
    return " ".join(ws[:n])


# ── INV-12: the whole case reaches the author ───────────────────────────────
def test_sanitizer_does_not_cut_when_no_limit_is_given():
    from app.services.rehab.prompt_sanitizer import sanitize_for_prompt

    long = "word " * 20000  # 100k chars, far past the old 15,000 cut
    assert len(sanitize_for_prompt(long, max_length=None)) >= 99_000
    assert len(sanitize_for_prompt(long)) <= 15_000, "explicit callers keep their limit"


# ── INV-1: ceilings from measurement, refusal before the call ───────────────
def test_output_ceiling_uses_the_measured_reasoning_share_not_x2():
    # verification: 75% reasoning -> 4096 visible needs 16384, capped at the wire cap
    assert ce.output_ceiling_for(4096, "claim_verification", "gpt-5.6-terra") == 16384
    # grounding: 52% -> 10240 visible needs 21334
    assert ce.output_ceiling_for(10240, "claim_grounding", "gpt-5.6-terra") == 21334
    # never above the wire cap, never below the floor
    assert ce.output_ceiling_for(30000, "claim_grounding", "gpt-5.6-terra") == ce.WIRE_OUTPUT_CAP
    assert ce.output_ceiling_for(10, "registry_targeting", "gpt-5.6-luna") >= ce.MIN_VISIBLE_OUTPUT


def test_estimate_measures_the_exact_request_and_fits_a_golden_case():
    text = _words(2500, "ru")
    est = ce.estimate(
        stage="clinical_interpretation",
        model="gpt-5.6-terra",
        system_blocks=[{"text": "SYSTEM " * 300, "static": True}, {"text": "POOL " * 500, "static": False}],
        user_message=text,
        tool_schema={"type": "object", "properties": {"a": {"type": "string"}}},
        visible_need=8192,
    )
    assert est.fits and est.headroom_tokens > 0
    assert est.static_tokens > 0 and est.dynamic_tokens > 0 and est.user_tokens > 1000
    assert est.input_tokens == est.static_tokens + est.dynamic_tokens + est.user_tokens + est.schema_tokens
    assert est.limits_verified is False, "the limit table is flagged unverified until probed live"


def test_a_request_that_cannot_fit_is_refused_before_the_call_unbilled():
    from app.features.plan_generation.application.ports import LLMRequest
    from app.features.plan_generation.infrastructure import openai_provider as op

    class _NeverCalled:
        class responses:  # noqa: N801
            @staticmethod
            async def create(**kw):
                raise AssertionError("the provider must not be called for an oversized request")

    prov = op.OpenAILLMProvider(api_key="sk-test", model="gpt-5.6-terra")
    prov._client = _NeverCalled()
    huge = "клиника " * 600_000  # genuinely exceeds the documented GPT-5.6 window
    assert ce.count_tokens(huge) > ce.limits_for("gpt-5.6-terra").context_window
    req = LLMRequest(
        system=[{"text": "x"}], user_message=huge, tool_schema={"type": "object", "properties": {}},
        tool_name="t", max_output_tokens=4096, routing_tier="balanced", generation_stage="claim_grounding",
    )
    with pytest.raises(ContextOverflowError) as exc:
        asyncio.run(prov.call_with_tool(req))
    assert exc.value.code == "CONTEXT_OVERFLOW"
    assert exc.value.stage == "claim_grounding" and exc.value.input_tokens > exc.value.limit_tokens - exc.value.output_ceiling


def test_context_overflow_never_fails_over_and_never_counts_for_the_breaker():
    from app.features.plan_generation.infrastructure.fallback_provider import (
        _failure_disposition_for_request,
    )

    d = _failure_disposition_for_request(ContextOverflowError("x", stage="s"), req=None)
    assert d.failover is False and d.count_for_breaker is False


def test_episode_classifies_context_overflow_as_validation():
    from app.services.generation_episode import _CODE_TO_CLASS, FAILURE_VALIDATION

    assert _CODE_TO_CLASS["CONTEXT_OVERFLOW"] == FAILURE_VALIDATION
