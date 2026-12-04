"""Pricing-drift guard: every Anthropic model the platform can actually run
MUST be priced in `_COST_TABLE`.

Root cause this prevents: `_estimate_cost` falls back to `_DEFAULT_PRICING` for
any unlisted model, so a production model absent from the table (this is exactly
what happened to `claude-opus-4-8`) is billed at the default rate silently — a
genuinely-misconfigured model becomes indistinguishable from a priced one, and
cost dashboards drift from reality with zero signal.

This test fails CI the moment a configured/shipped model is bumped without a
matching cost-table entry — so the drift is caught at PR time, not in prod. We
deliberately assert in CI (hard fail) rather than at process startup: a missing
pricing entry must never block a patient's plan from generating, only the merge.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.core.config import Settings
from app.features.plan_generation.infrastructure.anthropic_provider import _COST_TABLE

_ENV_EXAMPLE = Path(__file__).resolve().parents[4] / ".env.example"


def _anthropic_models_from_env_example() -> dict[str, str]:
    """Parse CLAUDE_MODEL / PLAN_V2_MODEL out of the shipped .env.example."""
    found: dict[str, str] = {}
    if not _ENV_EXAMPLE.exists():
        return found
    for line in _ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*(CLAUDE_MODEL|PLAN_V2_MODEL)\s*=\s*([^\s#]+)", line)
        if m:
            found[m.group(1)] = m.group(2)
    return found


def test_config_default_claude_model_is_priced():
    """The CLAUDE_MODEL config default must be present in _COST_TABLE."""
    default_model = Settings.model_fields["CLAUDE_MODEL"].default
    assert default_model, "CLAUDE_MODEL must ship a default"
    assert default_model in _COST_TABLE, (
        f"CLAUDE_MODEL default {default_model!r} is not in anthropic_provider._COST_TABLE — "
        f"add it (see the INVARIANT comment above the table) or costs will fall back to "
        f"the default Opus rate silently."
    )


def test_env_example_anthropic_models_are_priced():
    """Every claude-* model documented in .env.example must be priced."""
    models = _anthropic_models_from_env_example()
    assert models, ".env.example should document CLAUDE_MODEL / PLAN_V2_MODEL"
    for key, model in models.items():
        if model.lower().startswith("claude"):
            assert model in _COST_TABLE, (
                f".env.example pins {key}={model!r} but it is absent from _COST_TABLE — "
                f"add the pricing entry so this model is not billed at the silent default."
            )


def test_production_opus_model_is_priced():
    """Regression pin: the production plan-gen model must always be priced.

    claude-opus-4-8 was the live PLAN_V2_MODEL that fell through to the default
    rate; this line guarantees it (and any future explicitly-pinned prod model)
    can never regress out of the table unnoticed.
    """
    assert "claude-opus-4-8" in _COST_TABLE
