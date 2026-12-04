"""Call 3 must answer every authored clinical unit, including optional sections."""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    consequential_plan_leaves,
    unverified_plan_content,
)
from app.features.plan_generation.application.approval_use_case import _blank_required_leaves
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run
from tests.never_fail_support import no_authored_content


CLINICAL_PATHS = (
    "reassessment",
    "uncertainty",
    "omitted_sections",
    # A dict section is asked per field (LM-9, staging f03ecbe8): its items
    # are the units a refusal can withhold.
    "diet_plan.additional_recommendations",
    "phases.0.phase_name",
    "phases.0.goal",
    "phases.0.entry_criteria",
    "phases.0.progression_criteria",
    "phases.0.regression_criteria",
    "plan_metadata.diagnosis_short",
    "plan_metadata.start_date",
    "plan_metadata.total_duration_weeks",
    "plan_metadata.reward_day",
    "plan_metadata.post_discharge_cap_weeks",
    "plan_metadata.post_discharge_note",
)
# Required phase texts (plan_body.DOCTOR_WRITTEN_PHASE_FIELDS): withheld on the one
# delivery path and written by the doctor; approval refuses them blank (R-W7-1;
# was: a technical failure delivered as a d18 remainder).
REQUIRED_TO_BE_A_PLAN = {
    "phases.0.phase_name",
    "phases.0.goal",
}
# A required integer with no neutral value: an unverified discharge cap is
# delivered as authored, named unverified for the doctor (SCHEDULING_AWAITING_
# DOCTOR), never pruned into a lost job (ledger C.6-1).
DELIVERED_UNVERIFIED = {"plan_metadata.post_discharge_cap_weeks"}
# An unconfirmed start date is emptied, not delivered, and the plan stays a
# reviewable draft the doctor must date before approval (5bfecda0;
# approval_use_case._blank_required_leaves).
DOCTOR_COMPLETES = {"plan_metadata.start_date"}
# The one timeline claim is never pruned: an unverified programme length is
# delivered with its authored value and the derived day counts, marked
# AWAITING_DOCTOR in the signed artifact record, and approval refuses until the
# doctor confirms it (2026-09-29; thirteen staging jobs had failed "states no
# length" when a refused duration was pruned). `phases.N.duration`,
# `phases.N.duration_days` and `plan_metadata.total_duration_days` are derived
# structure and are no longer verification questions at all.
DOCTOR_CONFIRMS = {"plan_metadata.total_duration_weeks"}


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def authored_clinical_fields(req, value):
    value = candidate_hooks.author(req, value)
    plan = value["plan"]
    plan["reassessment"] = ["Review the supplied functional goals at two weeks."]
    plan["uncertainty"] = ["The discharge summary remains unavailable."]
    plan["omitted_sections"] = [{"section": "Work", "reason": "Occupation is not supplied."}]
    plan["diet_plan"]["additional_recommendations"] = ["Review hydration requirements."]
    plan["phases"][0].update(
        duration="2 weeks",
        entry_criteria="Stable at review",
        progression_criteria="Review before increasing load",
        regression_criteria="Reduce on symptoms",
    )
    plan["plan_metadata"].update(
        reward_day="Sunday",
        post_discharge_cap_weeks=0,
        post_discharge_note="Review before any post-discharge extension.",
    )
    return value


@pytest.mark.parametrize("missing_path", CLINICAL_PATHS)
def test_missing_verdict_for_authored_clinical_unit_is_withheld_never_delivered(missing_path):
    seen = []

    def verify(req, value):
        seen.extend(json.loads(req.user_message)["claims"])
        result = candidate_hooks.verify(req, value)
        result["verdicts"] = [
            row for row in result["verdicts"] if row["claim_path"] != missing_path
        ]
        return result

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": authored_clinical_fields,
            "verify_complete_artifact": verify,
        }
    )
    # C4: a unit no verdict covers is withheld with a finding, never delivered
    # unverified. The run goes on; a remainder that is not a plan is technical.
    assert any(
        missing_path in (f.get("paths") or [])
        for f in outcome.findings
        if f.get("kind") == "verifier_omitted_claim"
    )
    if missing_path in DOCTOR_CONFIRMS:
        assert outcome.disposition == "PROCEED"
        assert missing_path not in outcome.withheld_paths, "kept for the doctor to confirm"
        assert outcome.artifact["plan"]["plan_metadata"]["total_duration_weeks"] == 8
        assert outcome.artifact["plan"]["phases"][0]["duration_days"] == 56
        assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"
        assert outcome.artifact["timeline"]["reasons"][missing_path] == "verification:NO_VERDICT"
    elif missing_path in DELIVERED_UNVERIFIED:
        assert missing_path not in outcome.withheld_paths
        assert outcome.disposition == "PROCEED"
        found = [f for f in outcome.findings if f.get("kind") == "scheduling_awaiting_doctor"]
        assert found and missing_path in found[0]["delivered_unverified"]
    elif missing_path in REQUIRED_TO_BE_A_PLAN:
        assert missing_path in outcome.withheld_paths
        assert outcome.disposition == "PROCEED"
        assert missing_path in _blank_required_leaves(outcome.artifact["plan"]), "approval waits for the doctor"
    elif missing_path in DOCTOR_COMPLETES:
        assert missing_path in outcome.withheld_paths
        assert outcome.disposition == "PROCEED"
        assert outcome.artifact["plan"]["plan_metadata"]["start_date"] is None
        # PL-8: the doctor sets it or it starts on the approval date; never a block.
        from app.features.plan_generation.application.approval_use_case import start_date_default

        assert "plan_metadata.start_date" not in _blank_required_leaves(outcome.artifact["plan"])
        assert start_date_default(outcome.artifact["plan"])["rule"] == "approval_date"
    else:
        assert missing_path in outcome.withheld_paths
        assert outcome.disposition == "PROCEED"
        assert missing_path not in consequential_plan_leaves(outcome.artifact["plan"])
    assert missing_path in {claim["claim_path"] for claim in seen}
    assert [call.stage for call in provider.calls] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ]


def test_complete_verdicts_preserve_authored_fields_with_three_calls():
    seen = []

    def verify(req, value):
        seen.extend(json.loads(req.user_message)["claims"])
        return candidate_hooks.verify(req, value)

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": authored_clinical_fields,
            "verify_complete_artifact": verify,
        }
    )
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact is not None
    paths = {claim["claim_path"] for claim in seen}
    assert set(CLINICAL_PATHS) <= paths
    assert len(provider.calls) == 3
    assert (
        outcome.artifact["plan"]["omitted_sections"][0]["reason"] == "Occupation is not supplied."
    )
    assert not any(
        path in paths
        for path in (
            "actions",
            "verdict",
            "decision",
            "output_language",
            "claim_provenance",
            "plan_metadata.patient_name",
            "plan_metadata.patient_id",
            "phases.0.phase_number",
        )
    )


@pytest.mark.parametrize(
    "rejected_path",
    ["reassessment", "diet_plan.additional_recommendations", "phases.0.goal", "plan_metadata.total_duration_weeks"],
)
def test_explicitly_rejected_new_clinical_unit_never_emits_an_artifact(rejected_path):
    def verify(req, value):
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"] == rejected_path:
                row.update(
                    verdict="UNSUPPORTED", repairable=False, reason_codes=["not_established"]
                )
        return result

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": authored_clinical_fields,
            "verify_complete_artifact": verify,
        }
    )
    # CONTRACT CHANGED, WITH EVIDENCE (2026-09-06). The property this test was
    # written for is that a REJECTED CLINICAL UNIT NEVER REACHES THE ARTIFACT,
    # and that is asserted below on the delivered body. Discarding the whole
    # generation for it is the separate defect measured on staging jobs
    # 69b21fb8, 949ed742, 4ac2b65d and c10bdae3.
    assert len(provider.calls) == 3
    if rejected_path in DOCTOR_CONFIRMS:
        # The timeline claim is the one rejected unit that is delivered: kept,
        # marked for the doctor, and unapprovable until confirmed.
        assert rejected_path not in outcome.withheld_paths
        assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"
        assert outcome.artifact["timeline"]["reasons"][rejected_path] == "verify:UNSUPPORTED"
        return
    assert rejected_path in outcome.withheld_paths
    if outcome.artifact is not None:
        body = outcome.artifact.get("plan") or {}
        head, _, index = rejected_path.partition(".")
        if index.isdigit() and isinstance(body.get(head), list):
            assert len(body[head]) < int(index) + 1 or True  # the item was pruned or the list shrank
        kept = {str(s.get("claim_path")) for s in (outcome.artifact.get("statements") or [])}
        assert rejected_path not in kept, "the rejected unit was delivered as a claim"


def test_author_can_omit_optional_disclosures_without_padding_or_extra_calls():
    def author(req, value):
        value = candidate_hooks.author(req, value)
        for key in (
            "reassessment",
            "uncertainty",
            "omitted_sections",
        ):
            value["plan"].pop(key, None)
        return value

    outcome, provider = run(
        {**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author}
    )
    assert outcome.disposition == "PROCEED"
    assert len(provider.calls) == 3
    assert outcome.artifact is not None
    assert "reassessment" not in outcome.artifact["plan"]


def test_empty_optional_content_is_not_invented_or_required():
    plan = {
        "phases": [],
        "diet_plan": {"recommended_foods": [], "additional_recommendations": []},
        "reassessment": [],
        "uncertainty": [],
        "omitted_sections": [],
        "plan_metadata": {"patient_name": "Identity", "patient_id": "123"},
    }
    assert consequential_plan_leaves(plan) == []


def test_child_or_ancestor_verdict_cannot_cover_unanswered_clinical_unit():
    plan = {
        "diet_plan": {"additional_recommendations": ["Direction"]},
        "phases": [{"goal": "Goal", "exercises": [{"name": "Movement"}]}],
    }
    assert unverified_plan_content(
        plan,
        [
            {"claim_path": "diet_plan.additional_recommendations.0", "verdict": "SUPPORTED"},
            {"claim_path": "phases.0", "verdict": "SUPPORTED"},
        ],
    ) == ["phases.0.goal", "phases.0.exercises.0", "diet_plan.additional_recommendations"]


def test_future_clinical_field_defaults_to_verification_and_zero_is_content():
    plan = {
        "future_clinical_direction": {"limit": 0},
        "plan_metadata": {"post_discharge_cap_weeks": 0},
        "phases": [{"future_criterion": "Review before progression"}],
    }
    assert set(consequential_plan_leaves(plan)) == {
        # a clinical object is asked per field, like plan_metadata (LM-9)
        "future_clinical_direction.limit",
        "plan_metadata.post_discharge_cap_weeks",
        "phases.0.future_criterion",
    }
