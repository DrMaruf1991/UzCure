"""Unit tests for the GeneratedPlan aggregate + nested entities (Steps 19–23)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.features.plan_generation.domain import (
    Actions,
    DietPlan,
    DrugInteraction,
    Exercise,
    GeneratedPlan,
    Phase,
    PlanMetadata,
    SafetyAlert,
)


def test_plan_validates(sample_plan_payload):
    plan = GeneratedPlan.model_validate(sample_plan_payload)
    assert len(plan.phases) >= 1


def test_caution_does_not_invent_missing_clinical_scaffolding(sample_plan_payload):
    payload = dict(sample_plan_payload)
    payload["verdict"] = "caution"
    payload["decision"] = "caution"
    payload["plan_metadata"] = {**sample_plan_payload["plan_metadata"], "post_discharge_note": ""}
    payload["output_language"] = "ru"

    plan = GeneratedPlan.model_validate(payload)

    assert plan.plan_metadata.post_discharge_note == ""


def test_to_api_dict_preserves_clinical_evidence_and_strips_internal_registry_keys(sample_plan_payload):
    sample_plan_payload["phases"][0]["exercises"][0]["exercise_id"] = "TEST_ID_001"
    sample_plan_payload["phases"][0]["exercises"][0]["ai_suggested"] = True
    sample_plan_payload["phases"][0]["exercises"][0]["evidence_pmids"] = [
        "12345678",
        "23456789",
    ]
    sample_plan_payload["drug_interactions"] = [
        {
            "title": "Warfarin caution",
            "description": "Monitor INR.",
            "severity": "Caution",
            # A legacy stored row may still carry the retired tier label.
            "source": "deterministic",
            "patient_fact_ids": ["fact-01", "fact-02"],
            "evidence_ids": ["fdalabel:set:v1:drug_interactions"],
        }
    ]
    plan = GeneratedPlan.model_validate(sample_plan_payload)
    public = plan.to_api_dict()

    assert "exercise_id" not in public["phases"][0]["exercises"][0]
    assert "ai_suggested" not in public["phases"][0]["exercises"][0]
    assert public["phases"][0]["exercises"][0]["evidence_pmids"] == ["12345678", "23456789"]
    # REWRITTEN (SAF-C). This asserted `source == "deterministic"` was served as the
    # "trusted tier"; no code had produced that tier since alembic v1010 dropped the
    # oracle tables (staging: 0 deterministic interactions in 4/4 jobs), and the
    # product principle forbids an interaction table. The doctor now sees which of
    # the patient's medicines (fact ids) and which evidence an interaction rests on.
    interaction = public["drug_interactions"][0]
    assert "source" not in interaction
    assert interaction["patient_fact_ids"] == ["fact-01", "fact-02"]
    assert interaction["evidence_ids"] == ["fdalabel:set:v1:drug_interactions"]


def test_reward_day_is_optional_not_forced():
    """#7 root (reproduced live): reward_day was a REQUIRED field, forcing a weekly
    'reward/rest day' onto EVERY plan — including an emergency ABSTENTION where the
    system withholds a plan and says 'go to the ER', which then still carried
    'Reward day (rest): Sunday'. A weekly rest day is case-dependent, not universal,
    and never belongs on a withheld emergency plan. It MUST be optional so a plan can
    omit it. FAILS before the fix (required field → ValidationError)."""
    meta = PlanMetadata.model_validate(
        {
            "patient_name": "X",
            "patient_id": "1",
            "diagnosis_short": "d",
            "start_date": "2026-01-01",
            "post_discharge_cap_weeks": 0,
            "post_discharge_note": "",
        }
    )
    assert meta.reward_day == ""


_REMOVED_SECTIONS = (
    "referrals",
    "assessments",
    "outcome_measures",
    "intervention_programmes",
    "therapy_schedule",
    "care_coordination",
)


@pytest.mark.parametrize("field", _REMOVED_SECTIONS)
def test_removed_sections_never_reach_the_public_plan(field, sample_plan_payload):
    """Removed 2026-07-26 by product decision.

    A LEGACY stored result, or a provider that emits these keys unprompted, must
    be absorbed silently — `GeneratedPlan` is extra="ignore", so validation must
    neither fail nor carry the section through to `to_api_dict()`. This is the
    half that protects the ~existing plans already in the database; deleting the
    tool-schema declaration only stops NEW generations.
    """
    sample_plan_payload[field] = [{"anything": "legacy value"}]
    plan = GeneratedPlan.model_validate(sample_plan_payload)
    assert not hasattr(plan, field)
    assert field not in plan.to_api_dict()


def test_to_api_dict_keeps_origin_and_video_url(sample_plan_payload):
    """`origin` is the clean public provenance signal (doctor must see which
    exercises are AI-invented); `video_url` survives so a doctor-attached video
    round-trips. Both are KEPT while exercise_id/ai_suggested are still stripped."""
    sample_plan_payload["phases"][0]["exercises"][0]["exercise_id"] = "TEST_ID_001"
    sample_plan_payload["phases"][0]["exercises"][0]["ai_suggested"] = True
    sample_plan_payload["phases"][0]["exercises"][0]["origin"] = "ai_suggested"
    sample_plan_payload["phases"][0]["exercises"][0]["video_url"] = "https://vid/abc"
    plan = GeneratedPlan.model_validate(sample_plan_payload)
    public = plan.to_api_dict()
    ex = public["phases"][0]["exercises"][0]

    assert ex["origin"] == "ai_suggested"
    assert ex["video_url"] == "https://vid/abc"
    assert "exercise_id" not in ex
    assert "ai_suggested" not in ex


def test_exercise_origin_defaults_to_registry():
    ex = Exercise(name="A")
    assert ex.origin == "registry"
    assert ex.video_url == ""


def test_audit_meta_counts_internals():
    plan = GeneratedPlan(
        plan_metadata=PlanMetadata(
            patient_name="X",
            patient_id="0",
            diagnosis_short="t",
            start_date="2026-05-05",
            total_duration_weeks=4,
            total_duration_days=28,
            reward_day="Mon",
            post_discharge_cap_weeks=4,
            post_discharge_note="x",
        ),
        phases=[
            Phase(
                phase_number=1,
                phase_name="x",
                duration="1w",
                goal="g",
                exercises=[
                    Exercise(name="A", ai_suggested=True),
                    Exercise(name="B", exercise_id="REG_1"),
                ],
            )
        ],
        drug_interactions=[
            DrugInteraction(title="One", description="d", severity="Block"),
            DrugInteraction(title="Two", description="d", severity="Caution"),
        ],
        diet_plan=DietPlan(),
        actions=Actions(approve_button="A", edit_button="E", reject_button="R"),
    )
    meta = plan.audit_meta()
    assert meta["ai_suggested_exercise_count"] == 1
    # REWRITTEN (SAF-C): the deterministic/ai_extension split counted a tier with no
    # producer; there is one origin, retrieved evidence, and no tier is advertised.
    assert meta["drug_interactions"] == 2
    assert not any("deterministic" in key or "ai_extension" in key for key in meta)


def test_phase_min_one_exercise():
    """The AUTHOR must write one (the wire keeps minItems 1); a phase that
    verification emptied is representable so it can reach the doctor, and
    approval refuses it until the doctor adds one (ledger HX L-06)."""
    from app.features.plan_generation.application.approval_use_case import _blank_required_leaves
    from app.features.plan_generation.application.llm_functions import plan_tool_schema

    assert plan_tool_schema()["properties"]["phases"]["items"]["properties"]["exercises"]["minItems"] == 1
    phase = Phase(phase_number=1, phase_name="x", duration="1w", goal="g", exercises=[])
    assert "phases.0.exercises" in _blank_required_leaves({"phases": [phase.model_dump()]})


def test_severity_enum_locked():
    with pytest.raises(ValidationError):
        DrugInteraction(title="x", description="x", severity="Maybe")  # type: ignore[arg-type]


def test_phase_count_capped_at_8():
    base = {
        "plan_metadata": {
            "patient_name": "X",
            "patient_id": "0",
            "diagnosis_short": "t",
            "start_date": "2026-05-05",
            "total_duration_weeks": 4,
            "total_duration_days": 28,
            "reward_day": "Mon",
            "post_discharge_cap_weeks": 4,
            "post_discharge_note": "x",
        },
        "phases": [
            {
                "phase_number": i,
                "phase_name": "x",
                "duration": "1w",
                "goal": "g",
                "exercises": [{"name": "A"}],
            }
            for i in range(1, 10)  # 9 phases — should fail
        ],
        "diet_plan": {},
        "actions": {"approve_button": "A", "edit_button": "E", "reject_button": "R"},
    }
    with pytest.raises(ValidationError):
        GeneratedPlan.model_validate(base)


def test_extra_field_ignored_on_aggregate(sample_plan_payload):
    sample_plan_payload["unknown_top_level"] = "nope"
    plan = GeneratedPlan.model_validate(sample_plan_payload)
    assert "unknown_top_level" not in plan.model_dump()


def test_extra_field_ignored_in_nested_models(sample_plan_payload):
    sample_plan_payload["phases"][0]["exercises"][0]["llm_note"] = "extra"
    sample_plan_payload["phases"][0]["unknown_phase_key"] = "extra"
    sample_plan_payload["plan_metadata"]["unknown_meta_key"] = "extra"
    plan = GeneratedPlan.model_validate(sample_plan_payload)
    ex_dump = plan.phases[0].exercises[0].model_dump()
    assert "llm_note" not in ex_dump
    assert "unknown_phase_key" not in plan.phases[0].model_dump()
    assert "unknown_meta_key" not in plan.plan_metadata.model_dump()


# ──────────────────────────────────────────────────────────────────────────
# Safety alerts are explicit evidence-owned claims
# ──────────────────────────────────────────────────────────────────────────


def _minimal_plan(**overrides):
    base = dict(
        plan_metadata=PlanMetadata(
            patient_name="X",
            patient_id="0",
            diagnosis_short="t",
            start_date="2026-05-05",
            total_duration_weeks=4,
            total_duration_days=28,
            reward_day="Mon",
            post_discharge_cap_weeks=4,
            post_discharge_note="x",
        ),
        phases=[
            Phase(
                phase_number=1,
                phase_name="x",
                duration="1w",
                goal="g",
                exercises=[Exercise(name="A")],
            )
        ],
        diet_plan=DietPlan(),
        actions=Actions(approve_button="A", edit_button="E", reject_button="R"),
    )
    base.update(overrides)
    return GeneratedPlan(**base)


def test_drug_interactions_do_not_manufacture_safety_alerts():
    plan = _minimal_plan(
        safety_alerts=[],
        drug_interactions=[
            DrugInteraction(
                title="Warfarin + NSAID", description="Bleeding risk.", severity="Block"
            ),
            DrugInteraction(title="Statin note", description="Monitor.", severity="Caution"),
        ],
    )
    assert plan.safety_alerts == []


def test_safety_alerts_not_overwritten_when_llm_filled():
    existing = [SafetyAlert(alert="Fall risk", detail="Use handrail.")]
    plan = _minimal_plan(
        safety_alerts=existing,
        drug_interactions=[
            DrugInteraction(title="Block item", description="Danger.", severity="Block"),
        ],
    )
    assert len(plan.safety_alerts) == 1
    assert plan.safety_alerts[0].alert == "Fall risk"


def test_safety_alerts_empty_when_no_block_drug_interaction():
    plan = _minimal_plan(
        safety_alerts=[],
        drug_interactions=[
            DrugInteraction(title="Statin", description="Monitor.", severity="Caution"),
        ],
    )
    assert plan.safety_alerts == []


# ──────────────────────────────────────────────────────────────────────────
# Sprint-5: decision discriminator (proceed | caution)
# ──────────────────────────────────────────────────────────────────────────


def test_decision_defaults_to_proceed():
    plan = _minimal_plan()
    assert plan.decision == "proceed"


def test_decision_accepts_caution(sample_plan_payload):
    sample_plan_payload["decision"] = "caution"
    plan = GeneratedPlan.model_validate(sample_plan_payload)
    assert plan.decision == "caution"


def test_decision_rejects_unknown_values(sample_plan_payload):
    sample_plan_payload["decision"] = "withhold"
    with pytest.raises(ValidationError):
        GeneratedPlan.model_validate(sample_plan_payload)


def test_decision_persists_through_to_api_dict(sample_plan_payload):
    sample_plan_payload["decision"] = "caution"
    plan = GeneratedPlan.model_validate(sample_plan_payload)
    public = plan.to_api_dict()
    assert public["decision"] == "caution"


# ──────────────────────────────────────────────────────────────────────────
# B: PlanMetadata total_duration_weeks / total_duration_days — Optional
# ──────────────────────────────────────────────────────────────────────────


def test_plan_metadata_accepts_null_duration_weeks():
    meta = PlanMetadata(
        patient_name="X",
        patient_id="0",
        diagnosis_short="t",
        start_date="2026-05-07",
        total_duration_weeks=None,
        total_duration_days=28,
        reward_day="Mon",
        post_discharge_cap_weeks=4,
        post_discharge_note="x",
    )
    assert meta.total_duration_weeks is None


def test_plan_metadata_accepts_null_duration_days():
    meta = PlanMetadata(
        patient_name="X",
        patient_id="0",
        diagnosis_short="t",
        start_date="2026-05-07",
        total_duration_weeks=8,
        total_duration_days=None,
        reward_day="Mon",
        post_discharge_cap_weeks=4,
        post_discharge_note="x",
    )
    assert meta.total_duration_days is None


def test_plan_metadata_duration_constraint_still_applies():
    with pytest.raises(Exception):
        PlanMetadata(
            patient_name="X",
            patient_id="0",
            diagnosis_short="t",
            start_date="2026-05-07",
            total_duration_weeks=0,  # ge=1, should fail
            total_duration_days=28,
            reward_day="Mon",
            post_discharge_cap_weeks=4,
            post_discharge_note="x",
        )


# ──────────────────────────────────────────────────────────────────────────
# Every accepted phase exercise survives validation.
# ──────────────────────────────────────────────────────────────────────────


def test_all_eight_exercises_survive_in_order():
    phase = Phase(
        phase_number=1,
        phase_name="x",
        duration="1w",
        goal="g",
        exercises=[{"name": f"Ex{i}"} for i in range(8)],
    )
    assert [exercise.name for exercise in phase.exercises] == [f"Ex{i}" for i in range(8)]


def test_exercises_exactly_6_unchanged():
    phase = Phase(
        phase_number=1,
        phase_name="x",
        duration="1w",
        goal="g",
        exercises=[{"name": f"Ex{i}"} for i in range(6)],
    )
    assert len(phase.exercises) == 6


def test_exercises_below_6_unchanged():
    phase = Phase(
        phase_number=1,
        phase_name="x",
        duration="1w",
        goal="g",
        exercises=[{"name": "A"}, {"name": "B"}],
    )
    assert len(phase.exercises) == 2


# ──────────────────────────────────────────────────────────────────────────
# D: Caution discriminator normalizer
# ──────────────────────────────────────────────────────────────────────────


def test_caution_does_not_autofill_blank_post_discharge_note():
    plan = _minimal_plan(
        decision="caution",
        plan_metadata=PlanMetadata(
            patient_name="X",
            patient_id="0",
            diagnosis_short="t",
            start_date="2026-05-07",
            total_duration_weeks=4,
            total_duration_days=28,
            reward_day="Mon",
            post_discharge_cap_weeks=4,
            post_discharge_note="",
        ),
    )
    assert plan.plan_metadata.post_discharge_note == ""


def test_caution_does_not_overwrite_existing_post_discharge_note():
    plan = _minimal_plan(
        decision="caution",
        plan_metadata=PlanMetadata(
            patient_name="X",
            patient_id="0",
            diagnosis_short="t",
            start_date="2026-05-07",
            total_duration_weeks=4,
            total_duration_days=28,
            reward_day="Mon",
            post_discharge_cap_weeks=4,
            post_discharge_note="Doktor nazoratida davom eting.",
        ),
    )
    assert plan.plan_metadata.post_discharge_note == "Doktor nazoratida davom eting."


def test_caution_does_not_manufacture_alerts_from_interactions():
    plan = _minimal_plan(
        decision="caution",
        safety_alerts=[],
        drug_interactions=[
            DrugInteraction(title="A note", description="Watch it.", severity="Caution"),
            DrugInteraction(title="B note", description="Monitor.", severity="OK"),
        ],
    )
    assert plan.safety_alerts == []


def test_caution_preserves_interactions_in_their_owned_section():
    plan = _minimal_plan(
        decision="caution",
        safety_alerts=[],
        drug_interactions=[
            DrugInteraction(title="Block item", description="Danger.", severity="Block"),
            DrugInteraction(title="Caution item", description="Watch.", severity="Caution"),
        ],
    )
    assert plan.safety_alerts == []
    assert [item.title for item in plan.drug_interactions] == [
        "Block item",
        "Caution item",
    ]


def test_proceed_does_not_promote_caution_ok_interactions():
    plan = _minimal_plan(
        decision="proceed",
        safety_alerts=[],
        drug_interactions=[
            DrugInteraction(title="A note", description="Watch it.", severity="Caution"),
        ],
    )
    assert plan.safety_alerts == []


# ──────────────────────────────────────────────────────────────────────────
# Safety-alert topology remains provenance-stable
# ──────────────────────────────────────────────────────────────────────────


def test_safety_alerts_are_not_silently_reordered_or_deleted():
    """Validation cannot mutate positional claim paths after provenance is bound."""
    plan = _minimal_plan(
        verdict="proceed",
        safety_alerts=[
            SafetyAlert(alert="Monitor for DVT", detail="Watch calf swelling"),
            SafetyAlert(alert="Monitor for DVT", detail="Watch calf swelling"),  # exact
            SafetyAlert(alert="monitor for dvt", detail="Watch calf swelling."),  # near
            SafetyAlert(alert="Stop if chest pain", detail="Call 103"),
            SafetyAlert(
                alert="Monitor for DVT", detail="Watch for shortness of breath"
            ),  # same title, different detail -> kept
        ],
    )
    pairs = [(a.alert, a.detail) for a in plan.safety_alerts]
    assert pairs == [
        ("Monitor for DVT", "Watch calf swelling"),
        ("Monitor for DVT", "Watch calf swelling"),
        ("monitor for dvt", "Watch calf swelling."),
        ("Stop if chest pain", "Call 103"),
        ("Monitor for DVT", "Watch for shortness of breath"),
    ]


def test_safety_alerts_no_duplicates_preserved_unchanged():
    """A plan whose alerts are already distinct is returned untouched (both directions)."""
    plan = _minimal_plan(
        verdict="proceed",
        safety_alerts=[
            SafetyAlert(alert="A", detail="1"),
            SafetyAlert(alert="B", detail="2"),
        ],
    )
    assert [(a.alert, a.detail) for a in plan.safety_alerts] == [("A", "1"), ("B", "2")]


def test_caution_interaction_does_not_modify_existing_alerts():
    plan = _minimal_plan(
        verdict="caution",
        safety_alerts=[SafetyAlert(alert="Aspirin + warfarin", detail="Bleeding risk")],
        drug_interactions=[
            DrugInteraction(
                title="Aspirin + warfarin", description="Bleeding risk.", severity="Caution"
            ),
        ],
    )
    titles = [a.alert for a in plan.safety_alerts]
    assert titles.count("Aspirin + warfarin") == 1
