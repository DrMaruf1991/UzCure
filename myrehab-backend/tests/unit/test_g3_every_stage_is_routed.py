"""Every model call declares a tier. An unrouted call bills at the default model.

MEASURED. Staging job a2a86ea0 (2026-09-03), per-call ledger:

    idx | stage                      | model                | in   | out  | USD
      2 | registry_targeting         | gpt-5.6-luna         | 5133 |  232 | 0.0013
      4 | evidence_query_translation | gpt-5.5-2026-04-23   | 2353 |  157 | 0.0149
     20 | language_repair            | gpt-5.6-luna         |  218 |  153 | 0.0002

Every stage in the pipeline is routed except one. `evidence_query_translation`
turns a clinical phrase into at most six English search words, and it ran on the
provider's configured default — the most expensive model in the chain — because
its request carried no `routing_tier`. The identical work on the economy tier
bills USD 0.0007. Twenty times the price, on every generation.

This test walks the source: any `LLMRequest` that names a `generation_stage`
must also name a `routing_tier`, so a new stage cannot silently inherit the
default model again.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

FEATURE = Path(__file__).resolve().parents[2] / "app" / "features" / "plan_generation"

# Stages whose route is chosen at runtime by the router (`_route(...)`) rather
# than written literally at the call site.
ROUTED_BY_ROUTER = {"clinical_safety_interpreter.py", "use_case.py", "segmented_generator.py"}


def _requests(text: str) -> list[str]:
    """Every LLMRequest(...) literal in the file, as source text."""
    out, i = [], 0
    while True:
        i = text.find("LLMRequest(", i)
        if i == -1:
            return out
        depth, j = 0, i + len("LLMRequest")
        while j < len(text):
            if text[j] == "(":
                depth += 1
            elif text[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        out.append(text[i : j + 1])
        i = j + 1


@pytest.mark.parametrize("path", sorted(FEATURE.rglob("*.py")), ids=lambda p: p.name)
def test_a_request_that_names_a_stage_also_names_a_tier(path):
    text = path.read_text(encoding="utf-8")
    for req in _requests(text):
        if "generation_stage=" not in req:
            continue
        if path.name in ROUTED_BY_ROUTER and "routing_tier=" not in req:
            # These build their request from a GenerationRoute; assert that.
            assert "route." in req or "routing_tier" in req, (
                f"{path.name}: a staged request neither routes nor names a tier:\n{req[:400]}"
            )
            continue
        assert "routing_tier=" in req, (
            f"{path.name}: this staged request has no routing_tier, so it bills at the "
            f"provider default model:\n{req[:400]}"
        )


def test_no_call_site_hardcodes_a_model_id():
    """A model id belongs in the route table or the provider row, never at a call site."""
    bad = []
    for path in FEATURE.rglob("*.py"):
        for m in re.finditer(r'model\s*=\s*"(gpt-[^"]+|claude-[^"]+|gemini-[^"]+)"', path.read_text(encoding="utf-8")):
            bad.append(f"{path.name}: {m.group(0)}")
    assert not bad, "hardcoded model ids: " + "; ".join(bad)
