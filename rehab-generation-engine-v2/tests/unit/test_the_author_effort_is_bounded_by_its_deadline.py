"""G1 (2026-10-17, staging, jobs 6df8fd2b/169c5ebd/bc9a11d1/2b277bdf and the four of
01:26 UTC): the author's effort was stepped to high on claude-opus-5-5 whatever the
deadline; measured by replaying one stored request, high answers after 212 s of
silent reasoning and finishes at 377 s, medium 251 s, low 81 s, while the author's
dispatch deadline was 189-264 s. 8 of 8 author calls timed out. The budget now serves
the highest effort whose measured seconds fit the deadline, and records the cap."""
from __future__ import annotations

from app.features.plan_generation.application.candidate_budget import (
    CaseSignal,
    EFFORTS,
    budget_for,
    effort_within_deadline,
    stage_deadline,
)

MEASURED = {"low": 81.0, "medium": 251.0, "high": 377.0}


def test_the_measured_table_bounds_the_effort_both_ways():
    # a deadline that funds high keeps high (377 * 1.25 = 471.25)
    assert effort_within_deadline("high", 480, MEASURED) == ("high", None)
    # the run's deadlines fund only low: 264 < 251 * 1.25, 189 < 101.25? no: 81 * 1.25 = 101.25 <= 189
    for deadline in (189, 235, 248, 264):
        level, reason = effort_within_deadline("high", deadline, MEASURED)
        assert level == "low", (deadline, level)
        assert reason == "effort_capped_by_deadline:high->low"
    # medium fits from 314 s
    assert effort_within_deadline("high", 320, MEASURED) == ("medium", "effort_capped_by_deadline:high->medium")
    # a requested effort that fits is untouched
    assert effort_within_deadline("low", 150, MEASURED) == ("low", None)
    # even the lowest cannot fit: the lowest is served and the reason says unfunded
    assert effort_within_deadline("high", 60, MEASURED) == ("low", "effort_unfunded_by_deadline:high->low")
    # no table: nothing is bounded (the OpenAI path)
    assert effort_within_deadline("high", 60, {}) == ("high", None)
    assert EFFORTS == ("low", "medium", "high")


def _signal(complexity: str) -> CaseSignal:
    # moderate: one or two drivers (polypharmacy); complex: three (plus multimorbidity, contraindications)
    if complexity == "moderate":
        signal = CaseSignal(case_words=850, medication_count=11)
    else:
        signal = CaseSignal(case_words=850, medication_count=11, comorbidity_count=4, contraindication_count=1)
    assert signal.complexity_class == complexity, signal.complexity_drivers
    return signal


def test_budget_for_serves_a_fundable_effort_and_records_the_cap():
    # the run: author deadline 235 s on a moderate case, Anthropic (fixed author model)
    bounded = budget_for("author_grounded_rehabilitation_plan", _signal("moderate"), language="uz",
                         remaining_job_seconds=235 + 75, author_model_fixed=True, effort_seconds=MEASURED)
    assert bounded.thinking_effort == "low", bounded
    assert any(d.startswith("effort_capped_by_deadline:high->low") for d in bounded.drivers), bounded.drivers
    # the same case without the table: the deployed behaviour, effort high
    unbounded = budget_for("author_grounded_rehabilitation_plan", _signal("moderate"), language="uz",
                           remaining_job_seconds=235 + 75, author_model_fixed=True)
    assert unbounded.thinking_effort == "high"
    assert not any("effort_" in d for d in unbounded.drivers)
    # a deadline that funds medium serves medium
    roomy = budget_for("author_grounded_rehabilitation_plan", _signal("moderate"), language="en",
                       remaining_job_seconds=330 + 75, author_model_fixed=True, effort_seconds=MEASURED)
    assert roomy.thinking_effort == "medium", roomy


def test_the_adapter_table_is_read_from_settings(monkeypatch):
    from app.features.plan_generation.infrastructure import anthropic_provider as ap
    from app.features.plan_generation import settings as plan_settings

    monkeypatch.setenv("PLAN_V2_ANTHROPIC_AUTHOR_SECONDS_LOW", "81")
    monkeypatch.setenv("PLAN_V2_ANTHROPIC_AUTHOR_SECONDS_MEDIUM", "251")
    monkeypatch.setenv("PLAN_V2_ANTHROPIC_AUTHOR_SECONDS_HIGH", "377")
    plan_settings.get_plan_v2_settings.cache_clear() if hasattr(plan_settings.get_plan_v2_settings, "cache_clear") else None
    table = ap.effort_seconds_by_stage()
    assert table["author_grounded_rehabilitation_plan"] == {"low": 81.0, "medium": 251.0, "high": 377.0}
    assert table["assess_patient_context"] == {"low": 24.0, "medium": 93.0, "high": 180.0}, "measured 2026-10-17"
    monkeypatch.setenv("PLAN_V2_ANTHROPIC_AUTHOR_SECONDS_LOW", "0")
    monkeypatch.setenv("PLAN_V2_ANTHROPIC_ASSESS_SECONDS_LOW", "0")
    plan_settings.get_plan_v2_settings.cache_clear() if hasattr(plan_settings.get_plan_v2_settings, "cache_clear") else None
    assert ap.effort_seconds_by_stage() == {}


def test_the_assessment_is_served_at_medium_only_where_the_deadline_funds_it():
    """Measured 2026-10-17 (claude-sonnet-5-5, the stored en set-2 request): low 23 s read 15 facts and
    6 of 9 current medicines (17 of 28 numeric sentences unquoted); medium 93 s read 53 facts, 9 of 9,
    2 unquoted. Medium is the base. Under the 240 s budget the stage gets ~87 s and the bound serves
    low and says so; a 300 s budget funds medium."""
    table = {"low": 24.0, "medium": 93.0, "high": 180.0}
    assert effort_within_deadline("medium", 87, table) == ("low", "effort_capped_by_deadline:medium->low")
    assert effort_within_deadline("medium", 120, table) == ("medium", None)
    assert effort_within_deadline("medium", 20, table) == ("low", "effort_unfunded_by_deadline:medium->low")
    # the stage keeps the later mandatory stages' reserve: what remains minus that reserve is its deadline
    reserve = 300 - stage_deadline("assess_patient_context", remaining_s=300)
    bounded = budget_for("assess_patient_context", _signal("moderate"), language="en", remaining_job_seconds=reserve + 87, effort_seconds=table)
    assert bounded.thinking_effort == "low" and any(d.startswith("effort_capped_by_deadline:medium->low") for d in bounded.drivers), bounded
    roomy = budget_for("assess_patient_context", _signal("moderate"), language="en", remaining_job_seconds=reserve + 120, effort_seconds=table)
    assert roomy.thinking_effort == "medium", roomy
