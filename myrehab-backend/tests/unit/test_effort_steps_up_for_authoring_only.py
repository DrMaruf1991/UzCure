"""The complexity effort step belongs to authoring; the checking stages keep their base.

`budget_for` stepped reasoning effort on EVERY stage for a moderate case and
on every non-authoring stage for a complex one, so verify, repair and recheck
ran at "high". Measured over 48 h on staging (2026-09-29), high vs medium
means: verify 45.4 s vs 25.2 s, repair 15.6 s vs 8.4 s, recheck 21.5 s vs
11.6 s; job dbc44320 took 210 s where the checking stages at base effort
project to about 146 s. A verifier's job is to withhold, and more
deliberation did not withhold better. This pins the per-stage effort for
simple, moderate and complex cases.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for

SIMPLE = CaseSignal(case_words=60, fact_count=4)
MODERATE = CaseSignal(case_words=700, fact_count=18, medication_count=5, comorbidity_count=2)
COMPLEX = CaseSignal(
    case_words=3200, fact_count=40, medication_count=14, comorbidity_count=5,
    contraindication_count=3, domain_count=4, contradiction_count=2,
)

CHECKING = (
    "verify_complete_artifact",
    "repair_rejected_artifact_paths",
    "recheck_repaired_artifact_paths",
)


def test_the_fixtures_are_the_three_classes():
    assert SIMPLE.complexity_class == "simple"
    assert MODERATE.complexity_class == "moderate"
    assert COMPLEX.complexity_class == "complex"


@pytest.mark.parametrize("stage", CHECKING)
@pytest.mark.parametrize("signal", [SIMPLE, MODERATE, COMPLEX], ids=["simple", "moderate", "complex"])
def test_checking_stages_keep_their_base_effort_whatever_the_case(stage, signal):
    base = budget_for(stage, SIMPLE)
    budget = budget_for(stage, signal)
    assert budget.thinking_effort == base.thinking_effort == "medium"
    assert budget.routing_tier == "balanced"


def test_assess_keeps_its_base_effort():
    for signal in (SIMPLE, MODERATE, COMPLEX):
        assert budget_for("assess_patient_context", signal).thinking_effort == "low"


def test_authoring_alone_steps_effort_for_a_moderate_case_and_tier_for_a_complex_one():
    simple = budget_for("author_grounded_rehabilitation_plan", SIMPLE)
    moderate = budget_for("author_grounded_rehabilitation_plan", MODERATE)
    complex_ = budget_for("author_grounded_rehabilitation_plan", COMPLEX)
    assert simple.thinking_effort == "medium" and simple.routing_tier == "balanced"
    assert moderate.thinking_effort == "high" and moderate.routing_tier == "balanced"
    assert complex_.thinking_effort == "medium" and complex_.routing_tier != "balanced"
