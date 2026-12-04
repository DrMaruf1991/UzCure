"""Pure observation cannot authorize dispatch, approval, or settlement."""

import pytest

from app.features.plan_generation.application.dispatch_recovery_condition import (
    dispatch_recovery_condition,
)


@pytest.mark.parametrize(
    "document",
    [
        [],
        {"entries": []},
        {"entries": {"llm:private:prompt": None}},
        {"entries": {"llm:private:prompt": {"state": "invented"}}},
    ],
)
def test_malformed_checkpoint_is_explicitly_unknown_without_disclosing_contents(document):
    result = dispatch_recovery_condition(checkpoint=document, status="failed", error_code="GENERIC")
    assert result["state"] == "unknown" and result["checkpoint_pending_calls"] is None
    assert result["owner_action"] == "operator_reconciliation"
    assert "private" not in str(result) and "prompt" not in str(result)


@pytest.mark.parametrize("status", ["queued", "running"])
def test_pending_normal_work_is_in_flight_not_an_operator_fault(status):
    result = dispatch_recovery_condition(
        checkpoint={"entries": {"llm:author:hash": {"state": "pending"}}},
        status=status,
        error_code=None,
    )
    assert result["state"] == "in_flight" and result["owner_action"] == "none"


def test_explicit_unknown_error_survives_missing_checkpoint():
    result = dispatch_recovery_condition(
        checkpoint=None, status="failed", error_code="CANDIDATE_DISPATCH_UNRESOLVED"
    )
    assert result["state"] == "unresolved" and result["checkpoint_pending_calls"] is None


def test_remaining_pending_physical_receipt_overrides_partial_confirmation():
    result = dispatch_recovery_condition(
        checkpoint={"entries": {}},
        status="failed",
        error_code=None,
        reconciled=True,
        pending_receipts=1,
    )
    assert result["state"] == "unresolved"


def test_no_unknown_is_observed_without_inventing_proof():
    result = dispatch_recovery_condition(checkpoint=None, status="failed", error_code="OTHER")
    assert result["state"] == "none_observed" and result["checkpoint_state"] == "not_recorded"
