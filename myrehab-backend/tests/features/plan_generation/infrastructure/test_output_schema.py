"""Output JSON-Schema tests (Step 58).

The plan tool schema, generated from `GeneratedPlan` by
`llm_functions.plan_tool_schema` (§8.3), must:
1. Mirror domain `GeneratedPlan` shape exactly.
2. Use `additionalProperties: false` everywhere to reject extra fields.
3. List every required field at every nesting level.
4. Enum severity values + integer / null for nullable fields.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.llm_functions import plan_tool_schema


def test_schema_descriptions_carry_no_hardcoded_non_english_examples():
    """DEFECT B (reproduced live in a Uzbek-Cyrillic plan): the medication frequency
    field's description hardcoded a LATIN-SCRIPT UZBEK example ("Kuniga 2 marta"), so
    the model PARROTED it verbatim into a Cyrillic plan — Latin-script text in a
    single-script Cyrillic plan. Beyond that one bug it violates the universality
    mandate (no hardcoded language content in the schema). Descriptions must be
    language-agnostic; the model writes user-facing values in the OUTPUT language."""
    text = _all_description_text(plan_tool_schema()).lower()
    forbidden = ["kuniga", "marta", "ertalab", "kechqurun", "zarurat", "haftada", "kunlik"]
    present = [w for w in forbidden if w in text]
    assert not present, f"hardcoded non-English example(s) leaked into schema: {present}"


def test_reward_day_not_forced_in_plan_metadata():
    """#7 root: reward_day must NOT be a required plan_metadata field — forcing it
    put a weekly 'reward/rest day' on every plan, including emergency abstentions
    (reproduced live: an actionable=False PE referral carried reward_day='Sunday').
    The property stays (optional); it is removed from `required`."""
    pm = plan_tool_schema()["properties"]["plan_metadata"]
    assert "reward_day" not in pm["required"], "reward_day must be optional, not forced"
    assert "reward_day" in pm["properties"], "the optional property is still available"


def test_top_level_keys_match_api_contract():
    schema = plan_tool_schema()
    required = {
        "plan_metadata",
        "phases",
        "medication_schedule",
        "drug_interactions",
        "diet_plan",
        "safety_alerts",
        "actions",
        "verdict",
    }
    optional = {
        "goals",
        "decision",
        "abstention_reason",
        # Governed Call2 fields; the hand-written schema lacked them and
        # delivered_plan_schema added them. The entity declares them now, and
        # delivered_plan_schema still restates their author-facing shape.
        "reassessment",
        "untranslated_terms",
        "uncertainty",
        "omitted_sections",
    }
    assert set(schema["properties"].keys()) == required | optional
    assert set(schema["required"]) == required


# Removed 2026-07-26 by product decision. Asserted ABSENT rather than simply
# deleted from the `optional` set above: the exact-equality assertion would catch
# a re-addition, but not loudly enough to explain WHY it is wrong. Declaring any
# of these in the tool schema makes the model generate (and bill for) content the
# UI no longer renders anywhere.
_REMOVED_SECTIONS = (
    "referrals",
    "assessments",
    "outcome_measures",
    "intervention_programmes",
    "therapy_schedule",
    "care_coordination",
)

# Removed 2026-10-01 by owner decision: home monitoring, the doctor's notes, the
# pre-start clearance list and the plan-level stop criteria with their emergency
# action. Asserted ABSENT for the same reason as the sections above.
_RETIRED_2026_10_01 = (
    "monitoring_parameters",
    "doctor_notes",
    "pre_clearance_criteria",
    "emergency_stop_criteria",
    "emergency_action",
)


@pytest.mark.parametrize("field", _RETIRED_2026_10_01)
def test_retired_sections_are_not_in_the_schema(field):
    schema = plan_tool_schema()
    assert field not in schema["properties"]
    assert field not in schema["required"]


@pytest.mark.parametrize("field", _REMOVED_SECTIONS)
def test_removed_multidisciplinary_sections_are_not_in_the_schema(field):
    schema = plan_tool_schema()
    assert field not in schema["properties"], (
        f"{field!r} was removed from the plan output; re-declaring it here makes "
        "the LLM emit a section nothing renders."
    )
    assert field not in schema["required"]
    # Supplements consolidated INTO diet_plan (no longer a top-level block).
    diet_props = schema["properties"]["diet_plan"]["properties"]
    assert "supplements" in diet_props
    assert "supplements" in schema["properties"]["diet_plan"]["required"]


def test_decision_field_in_schema():
    schema = plan_tool_schema()
    decision = schema["properties"]["decision"]
    assert decision["type"] == "string"
    assert set(decision["enum"]) == {"proceed", "caution"}


def test_root_rejects_additional_properties():
    schema = plan_tool_schema()
    assert schema["additionalProperties"] is False


def test_phases_array_bounded():
    schema = plan_tool_schema()
    phases = schema["properties"]["phases"]
    assert phases["type"] == "array"
    # minItems is 0 so an abstaining verdict can emit an empty plan body; the
    # "non-abstaining plans need >=1 phase" rule is enforced in the entity.
    assert phases["minItems"] == 0
    assert phases["maxItems"] == 8


def test_verdict_enum_includes_fail_closed_states():
    schema = plan_tool_schema()
    assert set(schema["properties"]["verdict"]["enum"]) == {
        "proceed",
        "caution",
        "insufficient_information",
        "contraindicated",
        "evidence_unavailable",
    }
    assert "abstention_reason" in schema["properties"]


def test_phase_item_schema():
    item = plan_tool_schema()["properties"]["phases"]["items"]
    assert item["type"] == "object"
    assert item["additionalProperties"] is False
    assert set(item["required"]) == {
        "phase_number",
        "phase_name",
        "duration",
        # The same length as a number, required since c82c13c1: `duration` is
        # prose and the server re-parsed it to schedule the phase, which is
        # what failed on Uzbek's hyphenated ordinal (job 66dccc40).
        "duration_days",
        "goal",
        "exercises",
    }
    assert item["properties"]["phase_number"]["minimum"] == 1


def test_exercise_item_allows_null_id():
    ex = plan_tool_schema()["properties"]["phases"]["items"]["properties"]["exercises"][
        "items"
    ]
    eid = ex["properties"]["exercise_id"]
    assert eid["type"] == ["string", "null"]


def test_structured_exercise_slots_present_and_optional():
    """P1: dedicated structured clinical slots exist on the exercise schema and
    are OPTIONAL (never in `required`, so a thin plan is still valid and the LLM
    is never forced to retry). additionalProperties=False means they MUST be
    declared for the model to emit them."""
    ex = plan_tool_schema()["properties"]["phases"]["items"]["properties"]["exercises"][
        "items"
    ]
    slots = {
        "intensity",
        "laterality",
        "assistance_level",
        "weight_bearing",
        "hold_seconds",
        "rest_seconds",
        "monitoring",
        "contraindications",
    }
    assert slots.issubset(ex["properties"].keys())
    assert not (slots & set(ex["required"])), "structured slots must be optional"

    # THE RULE, NOT THE FACT IT ONCE RESTED ON.
    #
    # This pinned {progression, regression, precautions} ABSENT, citing an owner
    # decision of 2026-07-26: they fed ONLY the composer's "Guidance & safety"
    # column, that column was deleted, and an unrendered field is pure spend.
    #
    # The RULE is right and is kept. The FACT expired. Frontend `9520f06`
    # (2026-08-25) rebuilt the plan view and re-added `progression`,
    # `regression` AND `precautions` as first-class chips -- they are entries in
    # `ATTRIBUTES` at apps/web/src/components/uz/plan-workspace.tsx:74-85, read
    # as `exercise[attr.field]`. So for the month after that rebuild the doctor
    # had three chips that were STRUCTURALLY UNFILLABLE: the schema is
    # `additionalProperties: False`, so the model could not emit them however
    # the prompt asked.
    #
    # A pin on a fact silently inverts when the fact changes -- it stopped
    # protecting the budget and started enforcing a blank field. So the
    # assertion is now the rule itself: a field is in the schema IFF something
    # renders it.
    rendered_by_the_doctor_view = {"progression", "regression"}
    assert rendered_by_the_doctor_view.issubset(ex["properties"].keys()), (
        "plan-workspace.tsx renders these as chips; without a schema slot they "
        "are permanently blank"
    )
    assert not (rendered_by_the_doctor_view & set(ex["required"])), (
        "rendered does not mean mandatory -- these must stay declinable"
    )

    # `precautions` is now slotted, and the ORDER mattered.
    #
    # `plan_writer` used to bind `:notes` into the `precautions` COLUMN, and
    # `today_tasks` builds the patient's STOP RULES from that column -- so the
    # model's general remarks were reaching patients as safety instructions
    # while `Exercise.precautions` was never persisted. Slotting the field
    # before correcting that binding would only have added model prose to a
    # column already being misread. Both landed together.
    #
    # It also closes a four-language gap: the registry's precautions are
    # English-only, so `_surface_registry_safety` SUPPRESSED them for ru/uz/
    # uz-Cyrl. Authored through the schema, they are written in the plan's own
    # output language like every other prose field.
    assert "precautions" in ex["properties"], (
        "today_tasks turns this column into the patient's stop rules; without a "
        "slot it is either empty or carrying something that is not a precaution"
    )
    assert "precautions" not in ex["required"], "must stay declinable"

    # Fields nothing renders stay out, which is the original rule unchanged.
    unrendered = {"purpose", "starting_position", "breathing_cue", "equipment"}
    assert not (unrendered & set(ex["properties"].keys())), (
        f"{unrendered & set(ex['properties'].keys())} has no reader anywhere; "
        "every per-exercise field costs output tokens on every generation"
    )

    # `contraindications` must NEVER join that set: the post-generation safety
    # scan reads it (safety_check._scan_invented_contraindications). Dropping a
    # field a safety scan consumes in order to save tokens is not a trade we make.
    assert "contraindications" in ex["properties"]


def test_phase_entry_criteria_present_and_optional():
    """P1: phase entry_criteria (readiness gate to START the phase) exists and is
    optional (phase 1 may omit it)."""
    item = plan_tool_schema()["properties"]["phases"]["items"]
    assert "entry_criteria" in item["properties"]
    assert "entry_criteria" not in item["required"]


def test_severity_enum_locked():
    di = plan_tool_schema()["properties"]["drug_interactions"]["items"]
    assert di["properties"]["severity"]["enum"] == ["Caution", "OK", "Block"]


def test_diet_plan_required_subkeys():
    diet = plan_tool_schema()["properties"]["diet_plan"]
    assert set(diet["required"]) == {
        "tailored_for",
        "recommended_foods",
        "foods_to_avoid",
        "supplements",
        "additional_recommendations",
    }


def test_actions_three_button_keys():
    actions = plan_tool_schema()["properties"]["actions"]
    assert set(actions["required"]) == {
        "approve_button",
        "edit_button",
        "reject_button",
    }


def test_total_duration_weeks_bounded():
    pm = plan_tool_schema()["properties"]["plan_metadata"]
    weeks = pm["properties"]["total_duration_weeks"]
    assert weeks["minimum"] == 1
    assert weeks["maximum"] == 52


def _all_description_text(node) -> str:
    """Concatenate every 'description' string anywhere in the tool schema."""
    parts: list[str] = []

    def walk(n):
        if isinstance(n, dict):
            d = n.get("description")
            if isinstance(d, str):
                parts.append(d)
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    walk(node)
    return "\n".join(parts)


def test_schema_descriptions_carry_no_hardcoded_clinical_content():
    """Universality mandate — recurrence guard. The hand-written tool schema is
    NOT covered by the prompt's no-hardcoded-content guard, which is exactly how
    named instruments (Barthel/Berg/Fugl-Meyer/NIHSS ...) and condition-specific
    examples once leaked into the referrals/assessments/outcome_measures
    descriptions. Those bias a non-neuro case toward neuro tools. The schema must
    describe fields by PURPOSE/DOMAIN only; the model picks the instruments from
    the case. This bans re-introducing named clinical proper-nouns here.
    """
    text = _all_description_text(plan_tool_schema()).lower()
    forbidden = [
        "barthel",
        "berg balance",
        "fugl-meyer",
        "nihss",
        "rankin",
        "6-minute walk",
        "10-metre walk",
        "10-meter walk",
        "functional ambulation",
        "montreal cognitive",
        "moca",
        "glasgow coma",
        "ashworth",
        "speech-language therapy",
        "occupational therapy",
        "dysphagia",
        "aphasia",
        "crps",
        "afo",
    ]
    present = [t for t in forbidden if t in text]
    assert not present, (
        f"hardcoded clinical proper-nouns leaked into schema descriptions: {present}"
    )
