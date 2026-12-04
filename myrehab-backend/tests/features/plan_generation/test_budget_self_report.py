"""The time budget must be calibrated for the model that ACTUALLY runs.

THE DEFECT THIS PINS
--------------------
`settings.py::_derive_timeouts_from_model` computes every timeout from
`timeout_profile_for(self.PLAN_V2_MODEL)` and its docstring claims the budget
therefore "can never be silently mismatched to the running model".

That is false in production. The provider chain is built from the
`llm_provider_configs` DB table ordered by priority — NOT from PLAN_V2_MODEL.
Verified live 2026-07-26: PLAN_V2_MODEL is "claude-opus-4-8" while every
generated plan reports `__meta.model == "gpt-5.5"`.

It is harmless TODAY only by luck: an unknown model falls through to
_DEFAULT_TIMEOUT_PROFILE, which is the largest (Opus) profile, so both resolve to
(1020, 660). test_the_current_live_mismatch_is_harmless_by_luck pins exactly
that, so the day it stops being true a test says so instead of a doctor.

The dangerous case is a CONFIGURED model with a SMALLER profile than the RUNNING
one: the watchdog silently shrinks under a model that needs the full budget, and
the longest plans start dying on JOB_TIMEOUT with nothing explaining why.
`__meta.budget.matches` is the observable that makes this assertable per request.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.settings import timeout_profile_for

OPUS = (1020, 660)
SONNET = (840, 480)


def test_the_current_live_mismatch_is_harmless_by_luck():
    """Configured claude-opus-4-8 vs running gpt-5.5 — same numbers, today."""
    assert timeout_profile_for("claude-opus-4-8") == OPUS
    assert timeout_profile_for("gpt-5.5") == OPUS  # unknown -> largest, fail-safe
    assert timeout_profile_for("claude-opus-4-8") == timeout_profile_for("gpt-5.5")


def test_unknown_models_get_the_largest_budget_not_the_smallest():
    """The fail-safe that is currently masking the mismatch.

    If this ever flips to a small default, every non-Claude provider in the chain
    (openai, deepseek, gemini — all enabled live) inherits a budget calibrated for
    a faster model, and the hardest plans start timing out.
    """
    for unknown in ("gpt-5.5", "deepseek-chat", "gemini-2.5-pro", "", "something-new"):
        assert timeout_profile_for(unknown) == OPUS, unknown


def test_a_smaller_configured_profile_is_the_dangerous_shape():
    """Documents the failure this class produces, so it is recognised on sight."""
    configured = timeout_profile_for("claude-sonnet-4-6")  # if PLAN_V2_MODEL were this
    running = timeout_profile_for("gpt-5.5")  # what the DB chain actually serves
    assert configured == SONNET
    assert running == OPUS
    assert configured != running
    # The watchdog would be 180s tighter than the running model's own profile.
    assert running[0] - configured[0] == 180
    assert running[1] - configured[1] == 180


@pytest.mark.parametrize(
    "configured,actual,expected_match",
    [
        ("claude-opus-4-8", "gpt-5.5", True),  # today: masked by the fail-safe
        ("claude-opus-4-8", "claude-opus-4-8", True),
        ("claude-sonnet-4-6", "gpt-5.5", False),  # the dangerous shape
        ("claude-sonnet-4-6", "claude-opus-4-8", False),
    ],
)
def test_matches_flag_semantics(configured, actual, expected_match):
    """`__meta.budget.matches` is exactly a profile comparison — pin the meaning."""
    assert (timeout_profile_for(configured) == timeout_profile_for(actual)) is expected_match
