"""Acute holds preserve assessed guidance without inventing missing urgency."""
from __future__ import annotations

import copy

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome
from app.features.plan_generation.application.candidate_runner import CandidateHeld, clinical_context_assessment, candidate_safety_meta, to_generation_outcome
from app.features.plan_generation.domain.errors import ClinicalContextNeedsInput
from app.features.plan_generation.application.clinical_hold import project_clinical_hold_details
from app.features.plan_generation.application.llm_functions import PATIENT_CONTEXT_ASSESSMENT_SCHEMA


CASE = "New chest discomfort during transfer. Stop activity and call the supervising clinician."
POLICY = 'VERSIONED_POLICY_BUNDLE:\n{"rule": "Immediate clinician assessment; resume only after explicit clearance."}'


def explanation(text, quote, source="case_history"):
    return {"text": text, "source_id": source, "source_quote": quote}


def assessment():
    return {"acute_findings": [{
        "rule_id": "chest_discomfort", "state": "PRESENT", "source_ids": ["case_history"],
        "missing_information": ["Current symptom status"],
        "hold_details": {
            "patient_specific_concern": explanation("New transfer-related chest discomfort.", "New chest discomfort during transfer."),
            "supporting_evidence": [{"source_id": "case_history", "source_quote": "New chest discomfort during transfer."}],
            # Urgency is an interpretation of an actual supplied policy passage,
            # not the patient's use of the word urgent or a code-to-level table.
            "urgency": explanation("Immediate assessment", "Immediate clinician assessment; resume only after explicit clearance.", "policy_bundle"),
            "required_action": explanation("Stop and contact the supervising clinician.", "Stop activity and call the supervising clinician."),
            "reassessment_criteria": [explanation("Document clearance before resuming.", "Immediate clinician assessment; resume only after explicit clearance.", "policy_bundle")],
        },
    }]}


def project(value=None):
    return project_clinical_hold_details(value or assessment(), source_texts={"case_history": CASE}, policy_text=POLICY)


def test_typed_projection_preserves_patient_and_policy_evidence_in_public_hold():
    projected = project()
    outcome = CandidateOutcome(disposition="HOLD", artifact=None, clinical_hold_details=projected)
    public = clinical_context_assessment(outcome)["clinical_hold_details"][0]
    assert public["patient_specific_concern"] == "New transfer-related chest discomfort."
    assert public["urgency"] == "Immediate assessment"
    assert public["required_action"] == "Stop and contact the supervising clinician."
    assert public["reassessment_criteria"] == ["Document clearance before resuming."]
    assert public["field_evidence"]["urgency"][0]["source_id"] == "policy_bundle"
    assert public["interpretation_status"] == "assessment_with_source_attribution"
    assert not public["withheld_fields"]
    assert "clinical_hold_details" not in candidate_safety_meta(outcome)


def test_existing_assessments_do_not_gain_an_invented_urgency_or_action():
    value = assessment()
    del value["acute_findings"][0]["hold_details"]
    public = project(value)[0].as_dict()
    assert public["urgency"] is None
    assert public["required_action"] is None
    assert public["reassessment_criteria"] == []
    assert public["patient_specific_concern"] is None
    assert {row["field"] for row in public["withheld_fields"]} == {
        "urgency", "required_action", "reassessment_criteria", "patient_specific_concern", "supporting_evidence",
    }


def test_nonexistent_policy_quote_and_unknown_source_are_withheld_without_echoing_ids():
    value = assessment()
    details = value["acute_findings"][0]["hold_details"]
    details["urgency"]["source_quote"] = "Send to emergency now"  # absent from supplied policy
    details["required_action"]["source_id"] = "invented-person-name"
    public = project(value)[0].as_dict()
    assert public["urgency"] is None and public["required_action"] is None
    assert "invented-person-name" not in str(public)
    assert {row["field"] for row in public["withheld_fields"]} == {"urgency", "required_action"}


def test_absent_signals_do_not_become_acute_hold_cards_and_no_case_words_are_parsed():
    value = assessment()
    value["acute_findings"][0]["state"] = "ABSENT"
    assert project(value) == []
    assert project_clinical_hold_details({}, source_texts={"case_history": CASE}, policy_text=POLICY) == []


def test_new_optional_contract_and_old_saved_acute_rows_both_validate():
    schema = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["acute_findings"]
    rows = assessment()["acute_findings"]
    Draft202012Validator(schema).validate(rows)
    old = copy.deepcopy(rows)
    del old[0]["hold_details"]
    Draft202012Validator(schema).validate(old)


def test_acute_block_preserves_block_disposition_and_nonactionable_public_explanation():
    outcome = CandidateOutcome(disposition="BLOCK", artifact=None, clinical_hold_details=project())
    outcome.findings = [{"rule_kind": "ACUTE_SIGNAL_PRESENT", "subject": "chest_discomfort", "detail": "state PRESENT; policy requires BLOCK"}]
    with pytest.raises(ClinicalContextNeedsInput) as caught:
        to_generation_outcome(outcome, "en")
    public = caught.value.assessment
    assert public["disposition"] == "BLOCK"
    assert public["is_actionable"] is False and public["ready"] is False
    assert public["clinical_hold_details"][0]["urgency"] == "Immediate assessment"
    assert outcome.artifact is None


# C4 (P1-T9 round 2): an unrecognized rule beside an acute signal no longer
# refuses the projection; the acute kind decides it
# (test_reconciliation_acute_projection.py). Privacy and access stops still do,
# matched by the PRIVACY_* / AUTHORIZATION_* prefixes (nothing produces an
# AUTHORIZATION_* kind today; the prefix test there covers it).
@pytest.mark.parametrize("kind", ["PRIVACY_FIELD_NOT_ALLOWED", "PRIVACY_RESIDUAL_IDENTIFIER"])
def test_privacy_and_access_blocks_remain_restrictive_even_with_acute_details(kind):
    outcome = CandidateOutcome(disposition="BLOCK", artifact=None, clinical_hold_details=project())
    outcome.findings = [{"rule_kind": "ACUTE_SIGNAL_PRESENT"}, {"rule_kind": kind}]
    # Restrictive: no reconciliation hold renders the details. R1: the acute
    # signal is still named, as a failed clinical stop in fixed text.
    with pytest.raises(CandidateHeld) as raised:
        to_generation_outcome(outcome, "en")
    assert raised.value.code == "CANDIDATE_HELD:ACUTE_SIGNAL_UNDER_PRIVACY_STOP"
