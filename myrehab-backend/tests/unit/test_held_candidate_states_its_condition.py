"""A held three-layer run states its own condition on the record.

Live on staging (job 760fbfd0, build 5b7a70cb): the three-call path blocked
after one call and the job record said only "held for clinical review" —
no pipeline, no layer count, no reason. That is a hold nobody can audit.
"""
from __future__ import annotations

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome
from app.features.plan_generation.application.candidate_runner import (
    CandidateTechnicalFailure,
    to_generation_outcome,
)


def _held_outcome() -> CandidateOutcome:
    outcome = CandidateOutcome(disposition="BLOCK", artifact=None)
    outcome.logical_stages = ("assess_patient_context",)
    outcome.failure = "unknown_privacy_classification"
    outcome.findings.append(
        {
            "rule_kind": "PRIVACY_FIELD_NOT_ALLOWED",
            "subject": "patient_name",
            "detail": "classified DIRECT_IDENTIFIER; openai may receive ['CLINICAL_OPTIONAL', 'CLINICAL_REQUIRED']",
            "policy_rule_id": "provider_privacy_policies:openai",
        }
    )
    return outcome


def test_a_held_run_carries_its_pipeline_findings_and_reasons():
    # C4: a privacy BLOCK is a policy or configuration gap, so it is a
    # technical stop; it still carries the pipeline's findings and reasons.
    with pytest.raises(CandidateTechnicalFailure) as raised:
        to_generation_outcome(_held_outcome(), "en")
    held = raised.value
    assert held.code == "CANDIDATE_TECHNICAL_FAILURE:unknown_privacy_classification"
    trace = held.forensic_trace
    assert trace["pipeline"] == "three-layer"
    assert trace["logical_layers"] == ["assess_patient_context"]
    assert trace["disposition"] == "BLOCK"
    assert trace["findings"][0]["rule_kind"] == "PRIVACY_FIELD_NOT_ALLOWED"
    # The doctor-visible message names the reason, without case text.
    assert "PRIVACY_FIELD_NOT_ALLOWED" in held.message
    assert "patient_name" not in held.message or "DIRECT_IDENTIFIER" in held.message
