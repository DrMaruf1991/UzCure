import pytest
from app.features.plan_generation.application.safety_review import classify


@pytest.mark.parametrize("currency", ["NEGATED", "RESOLVED_OR_HISTORICAL", "UNCLEAR"])
@pytest.mark.parametrize("status", ["NONE", "UNCERTAIN"])
def test_generic_block_does_not_invent_a_current_emergency(currency, status):
    assert classify(
        acute_findings=[{"state": "UNCERTAIN", "currency": currency}],
        proposed_disposition="BLOCK", gate_disposition="PROCEED",
        current_acute_status=status,
    ) == "DOCTOR_ATTENTION"


def test_current_unresolved_finding_still_requires_activation_review():
    assert classify(acute_findings=[{"state": "UNCERTAIN", "currency": "CURRENT_UNRESOLVED"}],
        proposed_disposition="PROCEED", gate_disposition="PROCEED",
        current_acute_status="NONE") == "ACUTE_ACTIVATION_REVIEW"


def test_legacy_assessment_without_temporal_contract_keeps_its_block():
    assert classify(acute_findings=[], proposed_disposition="BLOCK",
        gate_disposition="PROCEED") == "ACUTE_ACTIVATION_REVIEW"
