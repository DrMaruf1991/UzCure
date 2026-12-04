"""The time budget must be sized for the model that ACTUALLY runs.

THE DEFECT THIS PINS
--------------------
`settings.py::_derive_timeouts_from_model` computes every deadline from
`timeout_profile_for(PLAN_V2_MODEL)` and its docstring claims the budget
therefore "can never be silently mismatched to the running model".

That was false. `PLAN_V2_MODEL` is an env var. The model that actually authors
the plan is `llm_provider_configs.default_model` of the highest-priority enabled
row — a different source of truth entirely. They were already out of step in
production on 2026-07-26: PLAN_V2_MODEL said "claude-opus-4-8" while every
generated plan reported `__meta.model == "gpt-5.5"`.

It stayed harmless purely by luck: an unknown model falls through to the largest
(Opus) profile, so both resolved to (1020, 660). The dangerous shape is a
CONFIGURED model with a SMALLER profile than the RUNNING one — the watchdog
silently shrinks under a model that needs the full budget, and the longest plans
start dying on JOB_TIMEOUT with nothing explaining why.

`resolve_timeout_budget()` is the fix: derive from the running model, let an
explicit ops override win, and say which happened. It sizes the watchdog; the
`__meta.budget` report that repeated it is gone (review M7).
"""

from __future__ import annotations

from app.features.plan_generation.settings import _contract_profile  # the contract from its one owner
import pytest

from app.features.plan_generation.jobs import worker as worker_mod
from app.features.plan_generation.jobs.worker import resolve_timeout_budget
from app.features.plan_generation.settings import get_plan_v2_settings, timeout_profile_for

OPUS = (1020, 660)
SONNET = (840, 480)


@pytest.fixture
def _settings(monkeypatch):
    """Mutate the cached settings object without persisting across tests."""
    s = get_plan_v2_settings()

    def _apply(*, model: str, explicit_outcome: bool):
        monkeypatch.setattr(s, "PLAN_V2_MODEL", model, raising=False)
        # A field is an OPERATOR OVERRIDE exactly when derivation never produced
        # its current value. Using model_fields_set here is what made the whole
        # feature dormant in production — see resolve_timeout_budget.
        current = s.PLAN_V2_OUTCOME_TIMEOUT_SECONDS
        values = dict(s._derived_timeout_values)
        if explicit_outcome:
            values.pop("PLAN_V2_OUTCOME_TIMEOUT_SECONDS", None)
        else:
            # Derived, and untouched since: recorded value == current value.
            values["PLAN_V2_OUTCOME_TIMEOUT_SECONDS"] = current
        monkeypatch.setattr(s, "_derived_timeout_values", values, raising=False)

    return _apply


def _running(monkeypatch, model: str):
    monkeypatch.setattr(worker_mod, "active_primary_model", lambda: model)


def test_budget_follows_the_running_model_not_the_env_var(_settings, monkeypatch):
    """THE FIX. Configured says Sonnet, the chain actually runs Opus.

    Before this, the watchdog would be sized 840s for a model whose profile is
    1020s — the exact silent shrink that kills the heaviest plans.
    """
    _settings(model="claude-sonnet-4-6", explicit_outcome=False)
    _running(monkeypatch, "claude-opus-4-8")

    model, profile, source = resolve_timeout_budget()

    assert model == "claude-opus-4-8"
    assert profile == OPUS
    assert source == "actual_model"
    assert profile != timeout_profile_for("claude-sonnet-4-6")


def test_an_explicit_ops_override_still_wins(_settings, monkeypatch):
    """A human deliberately setting the deadline is a decision, not drift."""
    _settings(model="claude-sonnet-4-6", explicit_outcome=True)
    _running(monkeypatch, "claude-opus-4-8")

    model, profile, source = resolve_timeout_budget()

    assert source == "env_override"
    assert model == "claude-sonnet-4-6", "an override must not be silently re-derived"
    assert profile == SONNET


def test_unknown_running_model_is_recorded_as_unknown_and_says_so(_settings, monkeypatch):
    """Honest degradation: never name a model nobody routed to (ledger LM-19).
    It reported the configured PLAN_V2_MODEL, a guess, as the running model."""
    _settings(model="claude-opus-4-8", explicit_outcome=False)
    _running(monkeypatch, "")

    model, profile, source = resolve_timeout_budget()

    assert model == "unknown"
    # The generation contract, as for every unprofiled model (V2-C85).
    assert profile == timeout_profile_for("unknown") == _contract_profile()  # guardrail + tail
    assert source == "routed_model_unknown"


def test_a_broken_provider_table_cannot_break_a_generation(_settings, monkeypatch):
    """Budget resolution is not allowed to be a new way for a plan to fail."""
    _settings(model="claude-opus-4-8", explicit_outcome=False)

    def _boom():
        raise RuntimeError("llm_provider_configs unreachable")

    monkeypatch.setattr(worker_mod, "active_primary_model", _boom)

    model, profile, source = resolve_timeout_budget()

    assert model == "unknown", "a guessed model name was recorded as the routed one"
    assert profile == timeout_profile_for("unknown") == _contract_profile()  # guardrail + tail
    assert source == "routed_model_unknown"


def test_the_live_2026_07_26_mismatch_would_now_resolve_to_the_running_model(
    _settings, monkeypatch
):
    """Replays the exact production state that exposed this."""
    _settings(model="claude-opus-4-8", explicit_outcome=False)
    _running(monkeypatch, "gpt-5.5")

    model, _profile, source = resolve_timeout_budget()

    assert model == "gpt-5.5", "the budget must track the model that actually served the plan"
    assert source == "actual_model"


def test_changing_the_model_at_runtime_is_not_mistaken_for_a_hand_set_deadline():
    """The misfire that an earlier draft of this fix had.

    A first attempt detected "assigned after derivation" by comparing the stored
    deadline against `timeout_profile_for(PLAN_V2_MODEL)`. That is wrong the
    moment the model changes at runtime: the stored number legitimately came from
    the PREVIOUS model, and the mismatch was misread as an operator override —
    which silently switched the budget back to the env var it was supposed to
    stop trusting. The recorded VALUE is compared instead.
    """
    s = get_plan_v2_settings()
    field = "PLAN_V2_OUTCOME_TIMEOUT_SECONDS"
    if field not in s.derived_timeout_fields:
        pytest.skip("deadline is a genuine env override in this environment")

    assert s.was_assigned_after_derivation(field) is False

    original = getattr(s, field)
    try:
        object.__setattr__(s, field, original + 7)
        assert s.was_assigned_after_derivation(field) is True, (
            "a hand-assigned deadline must be detected"
        )
    finally:
        object.__setattr__(s, field, original)

    assert s.was_assigned_after_derivation(field) is False
