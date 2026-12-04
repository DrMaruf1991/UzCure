"""LM-15: provenance states come from the verification, not from constants.

Every projected row said applicability "uncertain", conflict "unchecked" and
freshness "unknown" (398 of 398 staging rows), so the doctor's screen marked
every verified claim "Applicability needs review / Conflict check not
recorded". Only a SUPPORTED verdict is projected, and the verifier answers
NOT_APPLICABLE or CONTRADICTED for an inapplicable or contradicted claim.
"""
from app.features.plan_generation.application.claim_provenance_projection import (
    project_claim_provenance,
)
from tests.unit.test_claim_provenance_projection import fixture


def test_a_supported_evidence_claim_is_applicable_and_conflict_checked():
    (row,) = project_claim_provenance(**fixture())
    assert (row["applicability"], row["conflict_status"]) == ("applicable", "clear")


def test_no_stage_checks_currency_so_freshness_stays_unknown():
    (row,) = project_claim_provenance(**fixture())
    assert row["freshness_status"] == "unknown"


def test_a_patient_context_claim_has_no_evidence_conflict_check():
    args = fixture()
    args["statements"][0]["support"][0]["provenance"] = {
        "channel": "PATIENT_FACT", "patient_fact_id": "f1",
    }
    args["verdicts"][0]["source_ids"] = ["f1"]
    args["patient_fact_ids"] = ["f1"]
    (row,) = project_claim_provenance(**args)
    assert row["grounding_source"] == "patient_context"
    assert (row["applicability"], row["conflict_status"]) == ("applicable", "unchecked")
