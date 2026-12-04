"""A hold the model proposed reaches the doctor with the reason the model gave.

Staging chain 876c7845 -> a888c312 -> 733b3f33 -> 24fdb693 (2026-09-05):
layer 1 proposed HOLD with no policy finding behind it, and the doctor saw
"confirm the current clinical context". The contract now requires
`disposition_reason`, the pipeline records it as a finding, and the
reconciliation artifact asks the question the model actually asked.
"""
from __future__ import annotations

import pytest

from app.features.plan_generation.application.candidate_runner import (
    clinical_context_assessment,
    to_generation_outcome,
)
from app.features.plan_generation.application.llm_functions import (
    ASSESS_PATIENT_CONTEXT_PROMPT,
    AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
    PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
)
from app.features.plan_generation.domain.errors import ClinicalContextNeedsInput
from tests.bench import candidate_hooks as h
from tests.unit.test_codex_candidate_findings_wave2_2026_09_05 import run


def test_the_assessment_schema_requires_a_reason():
    assert "disposition_reason" in PATIENT_CONTEXT_ASSESSMENT_SCHEMA["required"]


def test_a_model_proposed_hold_carries_its_reason_to_the_doctor():
    def assess(req, v):
        v = h.assess(req, v)
        v["proposed_disposition"] = "HOLD"
        v["disposition_reason"] = "Anticoagulant dose today is not recorded (case_history)."
        return v

    o, p = run(assess=assess)
    # The plan is generated; the reason the model gave reaches the doctor on
    # it, in the model's own words, not a generic "confirm the context".
    assert o.disposition == "PROCEED" and o.artifact is not None
    kinds = [f.get("rule_kind") for f in o.findings]
    assert "MODEL_PROPOSED_DISPOSITION" in kinds
    review = o.artifact["safety_review"]
    assert review["state"] == "DOCTOR_ATTENTION"
    assert review["reason"] == "Anticoagulant dose today is not recorded (case_history)."


def test_the_prompts_state_the_two_rules_the_loop_needed():
    assert "SUPERSEDES" in ASSESS_PATIENT_CONTEXT_PROMPT
    assert "clinical_context_update" in ASSESS_PATIENT_CONTEXT_PROMPT
    assert "are NOT acute findings" in ASSESS_PATIENT_CONTEXT_PROMPT
    assert "LIMIT BEFORE YOU ABSTAIN" in AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT


def test_a_generic_question_is_only_the_last_resort():
    from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome

    outcome = CandidateOutcome(disposition="HOLD", artifact=None)
    assert clinical_context_assessment(outcome)["required_clinician_inputs"] == [
        "The assessment held the case for clinical review; confirm the current clinical context."
    ]
