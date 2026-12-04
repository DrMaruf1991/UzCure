"""The time budget must be calibrated for the model that ACTUALLY runs.

THE DEFECT THIS PINNED
----------------------
`settings.py::_derive_timeouts_from_model` computes every timeout from
`timeout_profile_for(self.PLAN_V2_MODEL)`, but the provider chain is built from
the `llm_provider_configs` table, not from PLAN_V2_MODEL (verified live
2026-07-26: PLAN_V2_MODEL "claude-opus-4-8", every plan `__meta.model ==
"gpt-5.5"`). An unknown model used to fall through to the LARGEST (Opus)
profile, (1020, 660), which made the mismatch "harmless by luck".

THE RULE NOW (V2-C85, C8-5, OM-20; decision D-1)
-----------------------------------------------
Every model the engine routes (OpenAI; the Anthropic adapters are deleted)
gets the 240 s attempt contract (D-1): the outcome watchdog is the attempt
deadline plus its finalization tail (200 s), the provider figure keeps the
validator's downstream reserve (140 s). Every call is cut to what remains of
that one clock, so "the largest known profile" only lengthened how long a
run and an unrecorded call were presumed alive. The Anthropic rows of the
table describe models no adapter serves; a configured Anthropic name against a
running OpenAI model is a mismatch `__meta.budget.matches` reports.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.settings import timeout_profile_for

OPUS = (1020, 660)
SONNET = (840, 480)
# The contract every routed model gets, from its one owner (settings._contract_profile: the
# execution guardrail + tail, and the provider figure under it), never a restated literal.
from app.features.plan_generation.settings import _contract_profile

CONTRACT = _contract_profile()


def test_a_routed_model_gets_the_generation_contract():
    for routed in ("gpt-5.5", "gpt-6-sol", "gpt-6-sol-2026-09-01"):
        assert timeout_profile_for(routed) == CONTRACT, routed


def test_unknown_models_get_the_contract_not_the_largest_budget():
    """The old fail-safe ("unknown -> largest") gave every routed model Opus's
    1020/660 s, beyond the field's own le=780 bound and far past the 240 s
    promise. An unknown model now gets the contract, the same clock every call
    is cut to."""
    for unknown in ("gpt-5.5", "deepseek-chat", "gemini-2.5-pro", "", "something-new"):
        assert timeout_profile_for(unknown) == CONTRACT, unknown


def test_the_contract_profile_fits_the_one_clock():
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_DEADLINE_SECONDS,
        GENERATION_FINALIZATION_TAIL_SECONDS,
    )

    outcome, provider = CONTRACT
    assert outcome == GENERATION_DEADLINE_SECONDS + GENERATION_FINALIZATION_TAIL_SECONDS
    assert provider < GENERATION_DEADLINE_SECONDS


def test_a_configured_anthropic_name_against_a_routed_model_is_a_mismatch():
    """Documents the shape `__meta.budget.matches` reports."""
    assert timeout_profile_for("claude-opus-4-8") == OPUS
    assert timeout_profile_for("claude-sonnet-4-6") == SONNET
    assert timeout_profile_for("claude-opus-4-8") != timeout_profile_for("gpt-5.5")


@pytest.mark.parametrize(
    "configured,actual,expected_match",
    [
        ("gpt-5.5", "gpt-6-sol", True),  # every routed model shares the contract
        ("claude-opus-4-8", "claude-opus-4-8", True),
        ("claude-opus-4-8", "gpt-5.5", False),  # a configured name no adapter serves
        ("claude-sonnet-4-6", "claude-opus-4-8", False),
    ],
)
def test_matches_flag_semantics(configured, actual, expected_match):
    """`__meta.budget.matches` is exactly a profile comparison — pin the meaning."""
    assert (timeout_profile_for(configured) == timeout_profile_for(actual)) is expected_match
