"""A three-layer HOLD is a question to the clinician, in the state the product has.

Staging job 808ea356 (2026-09-05): layer 1 reported a contradiction and two
acute signals; the run held correctly, and the job landed in `failed` with
an error code. The doctor's reconciliation form never appeared, so the hold
could not converge. A HOLD must raise the reconciliation state with the
questions, and so must a BLOCK unless it is a privacy or access stop (C4).
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome
from app.features.plan_generation.application.candidate_runner import (
    CandidateHeld,
    to_generation_outcome,
)
from app.features.plan_generation.domain.errors import ClinicalContextNeedsInput


def _held(disposition: str) -> CandidateOutcome:
    outcome = CandidateOutcome(disposition=disposition, artifact=None)
    outcome.logical_stages = ("assess_patient_context",)
    outcome.failure = "acute_risk_unresolved"
    outcome.findings.extend(
        [
            {
                "rule_kind": "FACT_CONTRADICTION",
                "subject": "medication_dose",
                "detail": "metformin 500 mg vs 1000 mg — sources case_history and case_history disagree; policy: HOLD",
            },
            {
                "rule_kind": "ACUTE_SIGNAL_PRESENT",
                "subject": "uncontrolled_hypertension",
                "detail": "state PRESENT; policy requires HOLD",
            },
            {
                "rule_kind": "ACUTE_SIGNAL_PRESENT",
                "subject": "chest_pain",
                "detail": "state UNCERTAIN; policy requires HOLD",
            },
        ]
    )
    return outcome


def test_a_hold_raises_the_reconciliation_state_with_the_questions():
    with pytest.raises(ClinicalContextNeedsInput) as raised:
        to_generation_outcome(_held("HOLD"), "en")
    assessment = raised.value.assessment
    assert assessment["artifact_type"] == "clinical_context_assessment"
    assert assessment["verdict"] == "insufficient_information"
    assert assessment["is_actionable"] is False
    assert assessment["pipeline"] == "three-layer"
    inputs = assessment["required_clinician_inputs"]
    assert any("medication_dose" in item for item in inputs)
    assert any("uncontrolled_hypertension" in item for item in inputs)
    assert any("chest_pain" in item for item in inputs)
    assert (
        assessment["clinical_data_conflicts"]
        and "metformin" in assessment["clinical_data_conflicts"][0]
    )
    assert assessment["uncertainty"] and "chest_pain" in assessment["uncertainty"][0]


def test_a_block_raises_the_same_questions_and_keeps_its_disposition():
    """C4: needs_clinician_input is the policy's acute/unstable dispositions or
    required-patient-fact gaps, whether the bundle gave them HOLD or BLOCK. A
    BLOCK is a clinical question unless it is a privacy or access stop; it is no
    longer a terminal verdict that a new generation can only hit again."""
    with pytest.raises(ClinicalContextNeedsInput) as raised:
        to_generation_outcome(_held("BLOCK"), "en")
    assessment = raised.value.assessment
    assert assessment["disposition"] == "BLOCK"
    assert assessment["is_actionable"] is False
    inputs = assessment["required_clinician_inputs"]
    assert any("medication_dose" in item for item in inputs)
    assert any("uncontrolled_hypertension" in item for item in inputs)
    assert any("chest_pain" in item for item in inputs)
    assert (
        assessment["clinical_data_conflicts"]
        and "metformin" in assessment["clinical_data_conflicts"][0]
    )
    assert assessment["uncertainty"] and "chest_pain" in assessment["uncertainty"][0]


def test_a_block_beside_a_privacy_stop_stays_a_terminal_failure():
    blocked = _held("BLOCK")
    blocked.findings.append({"rule_kind": "PRIVACY_FIELD_NOT_ALLOWED", "subject": "age"})
    with pytest.raises(CandidateHeld) as raised:
        to_generation_outcome(blocked, "en")
    assert raised.value.code == "CANDIDATE_HELD:ACUTE_SIGNAL_UNDER_PRIVACY_STOP"
    assert raised.value.forensic_trace["disposition"] == "BLOCK"
