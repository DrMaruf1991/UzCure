"""A plan that cannot be scheduled is caught at generation, not at approval.

Live on staging (build 47a20fd, 2026-09-07). Job 66dccc40 generated, verified
and delivered an Uzbek-Cyrillic plan as `succeeded`. The doctor reviewed it,
answered five safety findings and one media question, and the approval was
refused:

    409 PLAN_NOT_DELIVERABLE "phase 1 duration is required before delivery"

The plan states its phase length — as prose: `"duration": "1–3-ҳафталар"`. The
writer re-parses that into `rehab_phases.expected_duration_days`, and Uzbek
attaches its ordinal with a hyphen, so the parser's `N-M unit` pattern did not
match, the column stayed NULL, and the gate refused a plan that says exactly how
long its phase is.

The shallow root is a regex. The real one is that a quantity the SERVER
schedules with travelled as free text in four languages. These tests hold the
replacement: the author states a number, the writer prefers it, prose remains a
fallback for older artifacts, and a phase whose length the server cannot read is
a GENERATION problem rather than a surprise after a full review.
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_pipeline import (
    _phase_length_days,
    validate_plan_body,
)
from app.features.plan_generation.application.llm_functions import (
    AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT as PROMPT,
    GROUNDED_REHAB_PLAN_SCHEMA,
)
from app.features.plan_generation.infrastructure.plan_writer import _phase_days


def _phase(**over):
    base = {
        "phase_number": 1,
        "phase_name": "Биринчи босқич",
        "goal": "Хавфсиз юриш",
        "duration": "1–3-ҳафталар",
        "exercises": [{"name": "Юриш", "sets": 2, "reps": 10}],
    }
    base.update(over)
    return base


def test_the_number_the_author_states_is_what_the_schedule_uses():
    assert _phase_days(_phase(duration_days=21)) == 21
    assert _phase_length_days(_phase(duration_days=21)) == 21


def test_the_uzbek_phrase_that_broke_delivery_is_no_longer_the_only_source():
    """The prose that returned None is still None; the plan is not, because the
    number carries the length."""
    assert _phase_days(_phase()) is None
    assert _phase_days(_phase(duration_days=21)) == 21


def test_prose_still_works_for_artifacts_written_before_the_number_existed():
    assert _phase_days({"duration": "2 weeks"}) == 14
    assert _phase_days({"duration": "Weeks 1-3"}) == 21


def test_a_nonsense_number_falls_back_rather_than_scheduling_it():
    assert _phase_days(_phase(duration_days=0, duration="2 weeks")) == 14
    assert _phase_days(_phase(duration_days=True, duration="2 weeks")) == 14


def test_a_first_phase_the_server_cannot_schedule_fails_validation():
    plan = {
        "phases": [_phase()],
        "safety_alerts": ["x"],
    }
    problems = validate_plan_body(plan, doctor_completable=True)
    assert any("states no length the schedule can use" in p for p in problems), problems


def test_the_same_plan_passes_once_the_length_is_a_number():
    plan = {
        "phases": [_phase(duration_days=21)],
        "safety_alerts": ["x"],
    }
    problems = validate_plan_body(plan, doctor_completable=True)
    assert not any("length the schedule" in p for p in problems), problems


def test_the_wire_schema_accepts_the_number():
    phase = GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"]["properties"]["phases"]["items"]
    assert phase["properties"]["duration_days"]["type"] == "integer"
    assert phase["properties"]["duration_days"]["minimum"] == 1


def test_the_author_is_asked_for_both_and_told_which_one_schedules():
    assert "duration_days" in PROMPT
    assert "the number and never from the" in PROMPT
    assert "states its length twice" in PROMPT


def test_the_number_survives_the_domain_model():
    """The link that made the rest of this inert. `Phase.model_config` ignores
    extra keys, so a field added to the wire schema and to the plan writer was
    validated away before it reached the row: the artifact is rebuilt from this
    model on its way to storage."""
    from app.features.plan_generation.domain.entities import Phase

    phase = Phase.model_validate(
        {
            "phase_number": 1,
            "phase_name": "Биринчи босқич",
            "duration": "1–3-ҳафталар",
            "duration_days": 21,
            "goal": "Хавфсиз юриш",
            "exercises": [{"name": "Юриш", "sets": 2, "reps": 10}],
        }
    )
    assert phase.model_dump()["duration_days"] == 21


def test_a_phase_written_before_the_contract_still_validates():
    from app.features.plan_generation.domain.entities import Phase

    phase = Phase.model_validate(
        {
            "phase_number": 1,
            "phase_name": "Phase 1",
            "duration": "Weeks 1-3",
            "goal": "walk",
            "exercises": [{"name": "walk", "sets": 2, "reps": 10}],
        }
    )
    assert phase.model_dump()["duration_days"] is None
