"""LM-5 / C3-3: the price tier and the call's deadline answer one question.

`service_tier_policy` kept its own table of what later stages are owed - the
verifier held back 56.8 s (Fast repair p95 23.8 s + recheck p95 33.0 s) and the
repair 33.0 s - while the deadline every call is bound to
(`dispatch_budget.bind_to_generation_deadline`, owner decision D-1) gives the
verifier everything that remains and the repair half of it. A verification
whose Standard call fit the deadline it was actually given was bought Fast, at
twice the price, for an optional repair most runs never make (ledger: 14/16
verifies Fast; 6/18 would fit Standard).

The tier now reads the scheduler's own share (`stage_seconds_available`); this
file pins that the two can never disagree again. The Standard-tier speed
constants are unchanged (no Standard timing data is in the repository; their
re-measurement is a live step).

Offline: no provider, PubMed or database call.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.dispatch_budget import (
    stage_reserve_seconds,
    stage_seconds_available,
)
from app.features.plan_generation.application.service_tier_policy import (
    ADAPTIVE_STAGES,
    FAST,
    STANDARD,
    _SAFETY_MARGIN_S,
    choose_tier,
    projected_standard_seconds,
)

VERIFY = "verify_complete_artifact"
REPAIR = "repair_rejected_artifact_paths"
RECHECK = "recheck_repaired_artifact_paths"


@pytest.mark.parametrize("stage", sorted(ADAPTIVE_STAGES))
@pytest.mark.parametrize("items", [1, 3, 12, 30, 76, 120])
@pytest.mark.parametrize("remaining", [25.0, 40.0, 60.0, 75.0, 100.0, 112.0, 150.0, 180.0, 235.0])
def test_standard_exactly_when_it_fits_what_the_deadline_gives_this_stage(stage, items, remaining):
    decision = choose_tier(stage, items, remaining)
    fits = projected_standard_seconds(stage, items) + _SAFETY_MARGIN_S <= stage_seconds_available(stage, remaining)
    assert decision.tier == (STANDARD if fits else FAST), decision.as_observation()
    assert decision.reserve_after_s == pytest.approx(stage_reserve_seconds(stage, remaining))


def test_a_verification_that_fits_its_own_deadline_is_not_bought_fast():
    # 30 claims: 30 x 130.6 tokens x 13.4 ms = 52.5 s at Standard. With 100 s
    # left the verifier's bound deadline is 100 s; the old private reserve of
    # 56.8 s (52.5 + 56.8 + 10 = 119.3 > 100) bought Fast.
    assert stage_seconds_available(VERIFY, 100.0) == pytest.approx(100.0)
    decision = choose_tier(VERIFY, 30, 100.0)
    assert decision.tier == STANDARD, decision.as_observation()
    assert decision.reserve_after_s == 0.0


def test_a_repair_keeps_the_schedulers_half_for_its_recheck():
    # Repair: 20 s floor + 10 s margin must fit half of what remains.
    assert choose_tier(REPAIR, 1, 60.0).tier == STANDARD
    assert choose_tier(REPAIR, 1, 59.9).tier == FAST
    assert choose_tier(REPAIR, 1, 60.0).reserve_after_s == pytest.approx(30.0)


def test_nothing_the_projection_cannot_see_is_risked():
    assert choose_tier(VERIFY, None, 200.0).tier == FAST
    assert choose_tier(VERIFY, 10, None).tier == FAST
    assert choose_tier("author_grounded_rehabilitation_plan", 10, 200.0).tier == FAST
    assert choose_tier(VERIFY, 76, 112.0).tier == FAST  # 133 s projected > 112 s left
