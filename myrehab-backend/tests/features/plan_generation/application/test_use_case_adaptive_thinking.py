"""Use-case routing uses an explicit complexity contract, never prompt length."""

from __future__ import annotations




# ── provider: request effort wins, else budget-derived tier (pure resolver) ──
import pytest as _pytest  # noqa: E402
from app.features.plan_generation.infrastructure.anthropic_provider import (  # noqa: E402
    _thinking_effort_tier,
)


@_pytest.mark.parametrize(
    "request_effort,budget,expected",
    [
        ("low", 8192, "low"),  # per-request override wins over budget tier
        ("medium", 2048, "medium"),
        ("high", 2048, "high"),
        (None, 4096, "low"),  # fallback: budget-derived tiers
        (None, 8192, "medium"),
        (None, 16384, "medium"),
        (None, 20000, "high"),
        ("bogus", 8192, "medium"),  # invalid effort ignored -> budget fallback
    ],
)
def test_thinking_effort_tier_resolution(request_effort, budget, expected):
    assert _thinking_effort_tier(request_effort, budget) == expected
