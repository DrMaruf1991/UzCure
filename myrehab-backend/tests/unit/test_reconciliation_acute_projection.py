"""A clinician supersession disclosure must not hide an established acute BLOCK."""

from __future__ import annotations

from dataclasses import asdict

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome
from app.features.plan_generation.application.candidate_runner import (
    CandidateHeld,
    c4_hold,
    to_generation_outcome,
)
from app.features.plan_generation.application.clinical_hold import (
    ClinicalHoldDetail,
    HoldSourceEvidence,
)
from app.features.plan_generation.domain.errors import ClinicalContextNeedsInput
from app.features.plan_generation.policy import engine
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.services.generation_episode import public_failure
from tests.bench.candidate import BENCH_POLICY_PAYLOAD


def _outcome(extra_kind: str | None = None) -> CandidateOutcome:
    bundle = bundle_from_payload(BENCH_POLICY_PAYLOAD)
    supersession = engine.evaluate_contradictions(
        bundle,
        [
            {
                "kind": "diagnosis",
                "first_source_id": "case_history",
                "second_source_id": "clinical_context_update",
                "detail": "The clinician updated the recorded diagnosis.",
            }
        ],
    )
    assert [finding.rule_kind for finding in supersession] == ["FACT_SUPERSEDED_BY_CLINICIAN"]
    findings = [{"rule_kind": "ACUTE_SIGNAL_PRESENT"}, *(asdict(row) for row in supersession)]
    if extra_kind:
        findings.append({"rule_kind": extra_kind})
    return CandidateOutcome(
        disposition="BLOCK",
        artifact=None,
        findings=findings,
        clinical_hold_details=[
            ClinicalHoldDetail(
                rule_id="acute-fixture",
                state="PRESENT",
                source_ids=["clinical_context_update"],
                patient_specific_concern="The attested source reports an unresolved concern.",
                supporting_evidence=[
                    HoldSourceEvidence("clinical_context_update", "Concern remains unresolved.")
                ],
                required_action="Supplied clinician review instruction.",
            )
        ],
    )


def test_acute_successor_retains_patient_scoped_details_and_block_disposition():
    outcome = _outcome()
    with pytest.raises(ClinicalContextNeedsInput) as raised:
        to_generation_outcome(outcome, "en")
    assessment = raised.value.assessment
    assert assessment["disposition"] == "BLOCK"
    assert assessment["is_actionable"] is False
    assert assessment["ready"] is False
    assert assessment["clinical_hold_details"] == [
        detail.as_dict() for detail in outcome.clinical_hold_details
    ]
    assert assessment["findings"] == outcome.findings
    assert outcome.disposition == "BLOCK" and outcome.artifact is None


ACUTE_UNDER_PRIVACY = (
    "An acute-danger signal in this case needs clinical assessment before rehabilitation. "
    "A privacy stop withheld its details from this record."
)


@pytest.mark.parametrize(
    "extra_kind,failure",
    [
        # The gate path: engine.evaluate graded both in one pass and set no failure.
        ("PRIVACY_FIELD_NOT_ALLOWED", None),
        ("PRIVACY_FIELD_NOT_ALLOWED", "unknown_privacy_classification"),
        ("PRIVACY_RESIDUAL_IDENTIFIER", "unknown_privacy_classification"),
    ],
)
def test_an_acute_signal_beside_a_privacy_stop_is_a_clinical_stop_that_shows_no_content(
    extra_kind, failure
):
    """R1: a privacy stop must never hide an acute-danger signal. It is not the
    reconciliation hold (that renders assessment content and starts a
    successor job); it is a failed clinical stop in fixed system text."""
    outcome = _outcome(extra_kind)
    outcome.failure = failure
    with pytest.raises(CandidateHeld) as raised:
        to_generation_outcome(outcome, "en")
    held = raised.value
    assert held.code == "CANDIDATE_HELD:ACUTE_SIGNAL_UNDER_PRIVACY_STOP"
    assert public_failure("failed", held.code) == ("clinical", False)
    assert held.message.startswith(ACUTE_UNDER_PRIVACY)
    # Public reason codes only: no subject, no detail, no assessment content.
    for text in ("acute-fixture", "clinical_context_update", "diagnosis", "unresolved concern"):
        assert text not in held.message
    assert held.forensic_trace["findings"] == outcome.findings


@pytest.mark.parametrize("future_kind", ["PRIVACY_A_RULE_NOT_YET_WRITTEN", "AUTHORIZATION_SCOPE"])
def test_a_future_privacy_or_access_kind_is_restrictive_by_its_prefix(future_kind):
    """A privacy kind nobody added to a list must not let assessment content
    show under a privacy stop: PRIVACY_* and AUTHORIZATION_* are restrictive."""
    with pytest.raises(CandidateHeld) as raised:
        to_generation_outcome(_outcome(future_kind), "en")
    assert raised.value.code == "CANDIDATE_HELD:ACUTE_SIGNAL_UNDER_PRIVACY_STOP"


def test_a_privacy_quarantine_disclosure_is_not_a_stop():
    # PRIVACY_FIELD_QUARANTINED says facts were withheld downstream; the run
    # went on, so it does not refuse the acute projection.
    with pytest.raises(ClinicalContextNeedsInput):
        to_generation_outcome(_outcome("PRIVACY_FIELD_QUARANTINED"), "en")


@pytest.mark.parametrize(
    "beside",
    [
        {"rule_kind": "FACT_INTERNALLY_INCONSISTENT_SOURCE", "subject": "diagnosis"},
        {"kind": "fact_source_quote_invalid", "path": "facts[0].source_quote"},
        {"kind": "unverifiable_facts_withheld", "outcome": "PROCEED", "paths": ["facts[0]"]},
        {"rule_kind": "UNRECOGNIZED_GATE_KIND"},
    ],
)
def test_the_acute_signal_decides_an_acute_block_is_a_clinical_hold(beside):
    """C4: an acute gate BLOCK is a clinical hold (needs_clinician_input,
    outcome_kind clinical). A finding that only discloses beside it used to
    fail the subset test and turn the acute stop into a technical failure."""
    outcome = _outcome()
    outcome.findings.append(beside)
    with pytest.raises(ClinicalContextNeedsInput) as raised:
        to_generation_outcome(outcome, "en")
    assert raised.value.assessment["disposition"] == "BLOCK"
    assert any(
        reason["code"] == "acute_signal_present"
        for reason in c4_hold(raised.value.assessment)["reasons"]
    )
    assert public_failure("needs_clinician_input", None) == ("clinical", None)


def test_supersession_alone_cannot_manufacture_an_acute_projection():
    """A BLOCK that is not a privacy or access stop is a clinical question (C4),
    but a supersession disclosure never becomes an acute reason on its own."""
    outcome = _outcome()
    outcome.findings = [
        finding for finding in outcome.findings if finding["rule_kind"] != "ACUTE_SIGNAL_PRESENT"
    ]
    with pytest.raises(ClinicalContextNeedsInput) as raised:
        to_generation_outcome(outcome, "en")
    assessment = raised.value.assessment
    assert "acute_signal_present" not in {
        reason["code"] for reason in c4_hold(assessment)["reasons"]
    }
    assert not any("Acute signal" in item for item in assessment["required_clinician_inputs"])


def test_an_acute_block_without_projected_details_still_asks_the_acute_question():
    """The acute projection used to require clinical_hold_details as proof of an
    established gate. Only a privacy or access stop refuses it now; the pipeline
    projects the details before either gate runs, and a BLOCK without them still
    asks the acute question rather than ending as a technical dead end."""
    outcome = _outcome()
    outcome.clinical_hold_details = []
    with pytest.raises(ClinicalContextNeedsInput) as raised:
        to_generation_outcome(outcome, "en")
    assessment = raised.value.assessment
    assert assessment["disposition"] == "BLOCK" and assessment["clinical_hold_details"] == []
    assert "acute_signal_present" in {reason["code"] for reason in c4_hold(assessment)["reasons"]}
