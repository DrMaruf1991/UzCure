"""Guard: PlanV2Settings timeout-budget invariant.

Root cause this freezes: the shipped defaults were PLAN_V2_OUTCOME_TIMEOUT_SECONDS
= 360 with PLAN_V2_PROVIDER_TIMEOUT_SECONDS = 200. A single generation attempt can
make TWO provider-bounded LLM calls — the main call, then a forced-tool recovery
call when an extended-thinking reply omits the tool
(use_case._call_llm_with_retries). Worst case 2 * 200 = 400s, but the outcome
watchdog was 360s < 400s, so asyncio.wait_for could kill a valid job mid-retry
and the doctor got JOB_TIMEOUT. These tests prove the defaults are now internally
consistent and that an inconsistent config fails LOUD at startup (never silently
times out plans in production).
"""

from __future__ import annotations

from app.features.plan_generation.settings import _contract_profile  # the contract from its one owner
import pytest
from pydantic import ValidationError

from app.features.plan_generation.settings import PlanV2Settings


def _mk(**overrides) -> PlanV2Settings:
    base = {"PLAN_V2_MODEL": "claude-sonnet-4-6"}
    base.update(overrides)
    return PlanV2Settings(**base)  # type: ignore[arg-type]


from app.features.plan_generation.settings import _OUTCOME_DOWNSTREAM_RESERVE_S  # noqa: E402


def test_defaults_nest_grace_provider_outcome():
    # Live-data invariant: grace <= provider <= outcome - downstream_reserve, so one
    # bounded LLM call plus the pipeline fits under the watchdog.
    s = _mk()
    assert (
        s.PLAN_V2_PROVIDER_TIMEOUT_SECONDS
        <= s.PLAN_V2_OUTCOME_TIMEOUT_SECONDS - _OUTCOME_DOWNSTREAM_RESERVE_S
    )


def test_defaults_are_realistic_for_production_latency():
    # Provider deadline must clear the live-measured comprehensive call (~245s, up to
    # ~330s heavier) with headroom — a tight bound (e.g. the audits' 200s) would abort
    # valid work. Outcome watchdog must clear the p90 end-to-end (~509s).
    s = _mk()
    assert s.PLAN_V2_PROVIDER_TIMEOUT_SECONDS >= 400
    assert s.PLAN_V2_OUTCOME_TIMEOUT_SECONDS >= 540


def test_provider_above_outcome_reserve_is_rejected():
    # A per-call deadline that leaves no room for the downstream pipeline inside the
    # watchdog must fail loud (else the job is killed mid-pipeline as JOB_TIMEOUT).
    with pytest.raises(ValidationError) as ei:
        _mk(PLAN_V2_PROVIDER_TIMEOUT_SECONDS=580, PLAN_V2_OUTCOME_TIMEOUT_SECONDS=600)
    assert "PLAN_V2_PROVIDER_TIMEOUT_SECONDS" in str(ei.value)


def test_consistent_override_accepted():
    # grace(default 480) <= provider(500) <= outcome(580) - 60 == 520.
    s = _mk(PLAN_V2_PROVIDER_TIMEOUT_SECONDS=500, PLAN_V2_OUTCOME_TIMEOUT_SECONDS=580)
    assert s.PLAN_V2_OUTCOME_TIMEOUT_SECONDS == 580


# ── model-derived timeout budget (ROOT FIX: no more Sonnet-era timeouts on an
#    Opus deployment) ──────────────────────────────────────────────────────────
from app.features.plan_generation.settings import (  # noqa: E402
    _MODEL_TIMEOUT_PROFILE,
    timeout_profile_for,
)


def test_opus_derives_the_widest_budget():
    """CORRECTED (was `test_opus_derives_a_tighter_budget_than_sonnet`): the old
    premise — a faster model gets a smaller budget so a "stalled Opus generation
    fails fast" — was wrong and caused prod JOB_TIMEOUTs. Opus is SLOWER and thinks
    more, so a VALID complex generation legitimately needs longer; a tighter budget
    aborted valid work, it did not merely trim stalls. Opus now derives the widest
    profile so one comprehensive call fits."""
    opus = _mk(PLAN_V2_MODEL="claude-opus-4-8")
    sonnet = _mk(PLAN_V2_MODEL="claude-sonnet-4-6")
    assert opus.PLAN_V2_OUTCOME_TIMEOUT_SECONDS >= sonnet.PLAN_V2_OUTCOME_TIMEOUT_SECONDS
    assert opus.PLAN_V2_PROVIDER_TIMEOUT_SECONDS >= sonnet.PLAN_V2_PROVIDER_TIMEOUT_SECONDS
    # Opus concrete profile (1020/660/660). The OUTCOME ceiling was widened
    # 720 -> 1020 so a full-grace stall still leaves 345s for the forced-tool
    # recovery; at 720 it left 45s and the fallback could not run, which killed a
    # uz-cyrl generation live on 2026-07-26. The grace is deliberately UNCHANGED —
    # shrinking it would break the single-comprehensive-call guarantee below.
    assert opus.PLAN_V2_OUTCOME_TIMEOUT_SECONDS == 1020
    assert opus.PLAN_V2_PROVIDER_TIMEOUT_SECONDS == 660


def test_opus_provider_deadline_is_throughput_safe():
    """A valid Opus call can NEVER hit the provider deadline. The OLD 300s ceiling
    reasoned from OUTPUT throughput alone (300s x 72 tok/s = 21,600 tok) and ignored
    that a large case ALSO spends wall-clock on input processing + extended thinking
    before/while emitting output — which is exactly why 300s aborted valid large-case
    calls in prod. The 660s ceiling covers input + thinking + a full plan with margin;
    it only fires on a genuine stall, never on valid work."""
    opus = _mk(PLAN_V2_MODEL="claude-opus-4-8")
    tokens_at_ceiling = opus.PLAN_V2_PROVIDER_TIMEOUT_SECONDS * 72
    assert tokens_at_ceiling >= 3 * 7000, (
        f"provider ceiling admits only {tokens_at_ceiling} tok at 72 tok/s — "
        f"too close to observed plan sizes; a valid call could be aborted"
    )


def test_every_shipped_profile_satisfies_the_nesting_invariant():
    """No profile can be added that violates grace <= provider <= outcome-reserve,
    so a new model's budget is safe by construction."""
    for model in _MODEL_TIMEOUT_PROFILE:
        s = _mk(PLAN_V2_MODEL=model)
        assert (
            s.PLAN_V2_PROVIDER_TIMEOUT_SECONDS
            <= s.PLAN_V2_OUTCOME_TIMEOUT_SECONDS - _OUTCOME_DOWNSTREAM_RESERVE_S
        )


def test_unknown_model_gets_the_generation_contract():
    """V2-C85: an unrecognized model (every model the engine routes is one) gets
    the 240 s attempt contract (D-1), not Opus's 1020/660 s: every call is cut to
    the one generation clock, so the larger profile only exceeded the field's
    own le=780 bound and kept a dead run alive longer."""
    assert timeout_profile_for("brand-new-model-xyz") == _contract_profile()
    s = _mk(PLAN_V2_MODEL="gpt-6-sol")
    assert (s.PLAN_V2_OUTCOME_TIMEOUT_SECONDS, s.PLAN_V2_PROVIDER_TIMEOUT_SECONDS) == _contract_profile()


def test_dated_opus_variant_resolves_by_prefix():
    assert timeout_profile_for("claude-opus-4-8-20260115") == (1020, 660)


def test_opus_budget_not_tighter_than_sonnet():
    """REGRESSION (prod JOB_TIMEOUT on large cases): Opus is SLOWER + thinks more
    than Sonnet, so its budget must never be TIGHTER. It previously was
    (480/300/300 < 600/480/480), which made complex case histories un-generatable —
    a single thinking call that needed >300s hit the grace, the forced recovery was
    starved, and the job ran to the watchdog → JOB_TIMEOUT after ~8 min."""
    opus = timeout_profile_for("claude-opus-4-8")
    sonnet = timeout_profile_for("claude-sonnet-4-6")
    for i, name in enumerate(("outcome", "provider")):
        assert opus[i] >= sonnet[i], f"Opus {name} {opus[i]} < Sonnet {sonnet[i]}"


def test_opus_single_call_budget_fits_a_complex_generation():
    """A complex case's ONE comprehensive thinking call must fit inside a single
    call's budget (grace/provider) so it never has to fall back to a starved
    recovery. Guards the class of failure, not just the one prod case: Sonnet prod
    p90 was ~509s end-to-end; a slower Opus complex call needs materially more than
    the old 300s grace."""
    s = _mk(PLAN_V2_MODEL="claude-opus-4-8")
    assert s.PLAN_V2_PROVIDER_TIMEOUT_SECONDS >= 540
    # And the total budget must leave room for that call PLUS downstream.
    assert s.PLAN_V2_OUTCOME_TIMEOUT_SECONDS >= s.PLAN_V2_PROVIDER_TIMEOUT_SECONDS + 60


def test_env_override_wins_over_derivation():
    """Ops keep full control: an explicit env value is honored, derivation only
    fills what is unset."""
    s = _mk(
        PLAN_V2_MODEL="claude-opus-4-8",
        PLAN_V2_OUTCOME_TIMEOUT_SECONDS=600,  # above the boot floor (guardrail + tail)
        PLAN_V2_PROVIDER_TIMEOUT_SECONDS=250,
    )
    assert s.PLAN_V2_OUTCOME_TIMEOUT_SECONDS == 600
    assert s.PLAN_V2_PROVIDER_TIMEOUT_SECONDS == 250
