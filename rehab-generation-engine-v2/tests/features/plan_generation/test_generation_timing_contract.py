"""The attempt-deadline contract, measured offline against the real settings (D-1, V2-C85).

Decision D-1 (owner, 2026-10-04): at most 240 s per plan attempt, configurable
(PLAN_V2_GENERATION_DEADLINE_SECONDS), default 240. One clock bounds every
provider call, technical retry, rate-limit wait, repair, recheck and the job
watchdog; every per-call deadline is derived from what remains of it.

Pinned here, offline, in all four languages:
- the routed leaf's per-request ceiling is the attempt deadline (no second number);
- the abandonment window of a call row without a recorded deadline;
- every routed model's timeout profile;
- a normal case's call deadlines, evidence window and finalization reserve,
  each consuming everything it is given, end inside the attempt deadline, and
  no stage is ever given more than remains (it was 613-716 s of independent
  per-stage constants, candidate_budget.stage_deadline, before the fix);
- the job watchdog the worker arms for an attempt is the deadline plus the
  finalization tail (it was min(900, 5 + the worst-case stage sum) = 706-778 s).
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.features.plan_generation.application import dispatch_budget
from app.features.plan_generation.application.dispatch_budget import (
    GENERATION_DEADLINE_SECONDS,
    GENERATION_FINALIZATION_RESERVE_SECONDS,
    GENERATION_FINALIZATION_TAIL_SECONDS,
    MIN_PROVIDER_CALL_SECONDS,
)
from app.features.plan_generation.infrastructure.unresolved_dispatch import (
    IN_FLIGHT_GRACE_SECONDS,
    in_flight_until,
    unrecorded_deadline_seconds,
)
from app.features.plan_generation.settings import get_plan_v2_settings, timeout_profile_for

STAGES = (
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
)
LANGUAGES = ("en", "ru", "uz", "uz-cyrl")
# Owner decision 2026-10-13 (supersedes D-1): 240 s is the SLO every job is measured against;
# the execution guardrail is 360 s. Read from the owning constants, never literals.
DEADLINE = GENERATION_DEADLINE_SECONDS
SLO = 240.0
CONTRACT_END = DEADLINE + GENERATION_FINALIZATION_TAIL_SECONDS


def generation_deadline_seconds() -> float:
    return dispatch_budget.generation_deadline_seconds()


def routed_leaf_ceiling_seconds() -> float:
    return dispatch_budget.routed_leaf_ceiling_seconds()


def test_the_owner_decision_is_a_240_s_slo_and_a_360_s_guardrail():
    from app.features.plan_generation.application.dispatch_budget import GENERATION_SLO_SECONDS

    assert GENERATION_SLO_SECONDS == SLO
    assert GENERATION_DEADLINE_SECONDS == 360.0
    assert generation_deadline_seconds() == DEADLINE


def test_the_deadline_is_configurable_within_the_owner_maximum(monkeypatch):
    monkeypatch.setenv("PLAN_V2_GENERATION_DEADLINE_SECONDS", "300")
    assert generation_deadline_seconds() == 300.0
    assert routed_leaf_ceiling_seconds() == 300.0
    # Below the derived minimum no stage plan can be funded; above 360 s is past the guardrail.
    for refused in ("361", str(int(dispatch_budget.GENERATION_DEADLINE_MIN_SECONDS) - 1), "nan"):
        monkeypatch.setenv("PLAN_V2_GENERATION_DEADLINE_SECONDS", refused)
        with pytest.raises(ValueError):
            generation_deadline_seconds()


def test_the_routed_leaf_never_holds_a_request_past_the_generation_deadline():
    ceiling = routed_leaf_ceiling_seconds()
    longest_bound_call = DEADLINE - GENERATION_FINALIZATION_RESERVE_SECONDS
    assert longest_bound_call <= ceiling <= DEADLINE


def test_an_unrecorded_call_holds_the_patient_no_longer_than_the_contract():
    started = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
    held = (in_flight_until(started, None) - started).total_seconds()
    assert unrecorded_deadline_seconds() <= DEADLINE
    assert held <= DEADLINE + IN_FLIGHT_GRACE_SECONDS, held


@pytest.mark.parametrize("model", ["gpt-6-sol", "gpt-5.5", "unknown"])
def test_every_routed_model_profile_fits_the_contract(model):
    outcome, provider = timeout_profile_for(model)
    assert outcome <= CONTRACT_END
    assert provider <= DEADLINE


def test_the_settings_a_routed_deployment_derives_fit_the_contract(monkeypatch):
    from app.features.plan_generation.settings import PlanV2Settings

    monkeypatch.setenv("PLAN_V2_MODEL", "gpt-6-sol")
    monkeypatch.delenv("PLAN_V2_OUTCOME_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("PLAN_V2_PROVIDER_TIMEOUT_SECONDS", raising=False)
    settings = PlanV2Settings(_env_file=None)
    assert settings.PLAN_V2_GENERATION_DEADLINE_SECONDS == DEADLINE
    assert settings.PLAN_V2_OUTCOME_TIMEOUT_SECONDS <= CONTRACT_END
    assert settings.PLAN_V2_PROVIDER_TIMEOUT_SECONDS <= DEADLINE


def _walk(language: str, *, evidence_window: float) -> list[tuple[str, float, float]]:
    """Every stage of one attempt consuming ALL it is given, in pipeline order:
    (stage, deadline given, seconds remaining when it was given)."""
    from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for
    from app.features.plan_generation.application.dispatch_budget import evidence_time_budget

    signal = CaseSignal(case_words=300)
    remaining = DEADLINE - GENERATION_FINALIZATION_RESERVE_SECONDS
    walked = []
    for stage in (
        "assess_patient_context",
        "evidence_retrieval",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
        "repair_rejected_artifact_paths",
        "recheck_repaired_artifact_paths",
    ):
        if stage == "evidence_retrieval":
            given = evidence_time_budget(configured=evidence_window, batches=1, remaining=remaining)
        else:
            given = budget_for(
                stage, signal, language=language, remaining_job_seconds=remaining
            ).deadline_s
        walked.append((stage, float(given), remaining))
        remaining -= given
    return walked


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_normal_cases_call_deadlines_and_overheads_fit_the_guardrail(language):
    evidence = get_plan_v2_settings().PLAN_V3_EVIDENCE_DEADLINE_SECONDS
    walked = _walk(language, evidence_window=evidence)
    for stage, given, remaining in walked:
        assert given <= remaining, (stage, given, remaining)
    total = sum(given for _, given, _ in walked) + GENERATION_FINALIZATION_RESERVE_SECONDS
    assert total <= DEADLINE, walked
    # The mandatory calls are each guaranteed a real window even when every
    # stage before them used everything it was given.
    given = {stage: seconds for stage, seconds, _ in walked}
    for stage in STAGES:
        assert given[stage] >= MIN_PROVIDER_CALL_SECONDS, walked


@pytest.mark.parametrize("language", LANGUAGES)
async def test_the_default_job_watchdog_fits_the_contract(language, monkeypatch, tmp_path):
    """The watchdog the worker arms around one attempt (asyncio.wait_for around
    run_candidate_generation), read from the running worker."""
    from tests.features.plan_generation.test_one_attempt_clock_bounds_every_stage import (
        armed_watchdog_seconds,
    )

    watchdog = await armed_watchdog_seconds(monkeypatch, tmp_path, language)
    assert 0 < watchdog <= DEADLINE - 30, watchdog
