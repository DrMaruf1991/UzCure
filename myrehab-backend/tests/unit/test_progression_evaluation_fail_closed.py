from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints.phase_progression import _require_approved_plan
from app.services.universal_progression import evaluate_phase_readiness, get_missing_measurements


def test_free_text_criteria_do_not_trigger_automatic_progression():
    result = evaluate_phase_readiness(
        current_phase=1,
        progress_criteria=["Pain <= 3/10"],
        regress_criteria=["Pain > 6/10"],
        patient_metrics={"pain_score": 2},
    )

    assert result["recommended_action"] == "hold"
    assert result["ready_to_advance"] is False
    assert result["needs_regression"] is False
    assert result["confidence"] == 0.0
    assert result["met_count"] == 0
    assert result["total_count"] == 0
    assert result["criteria_details"] == []


def _criterion(action="advance", **overrides):
    value = {
        "criterion_id": "approved-criterion-1",
        "metric": "functional_measure",
        "unit": "score",
        "operator": "gte",
        "threshold": 7,
        "action": action,
        "basis": "measurable_outcome",
        "evidence_id": "source-1",
        "evidence_version": "2026-01",
    }
    value.update(overrides)
    return value


def test_evidence_linked_measurable_policy_can_advance():
    result = evaluate_phase_readiness(1, [_criterion()], [], {"functional_measure": 8})
    assert result["recommended_action"] == "advance"
    assert result["ready_to_advance"] is True
    assert result["confidence"] == 1.0


def test_regression_boundary_takes_precedence_over_advancement():
    result = evaluate_phase_readiness(
        2,
        [_criterion()],
        [_criterion("regress", criterion_id="regress-1", operator="lte", threshold=2)],
        {"functional_measure": 1},
    )
    assert result["recommended_action"] == "regress"
    assert result["needs_regression"] is True


def test_adherence_alone_cannot_drive_progression():
    result = evaluate_phase_readiness(
        1,
        [_criterion(metric="adherence", unit="percent", basis="adherence")],
        [],
        {"adherence": 100},
    )
    assert result["recommended_action"] == "hold"


def test_evidence_linked_escalation_boundary_has_highest_precedence():
    result = evaluate_phase_readiness(
        2,
        [_criterion()],
        [_criterion("escalate", criterion_id="escalate-1", operator="lte", threshold=9)],
        {"functional_measure": 8},
    )
    assert result["recommended_action"] == "escalate"
    assert result["ready_to_advance"] is False


def test_free_text_criteria_are_not_mislabeled_as_missing_measurements():
    assert get_missing_measurements(["Pain <= 3/10"], {"pain_score": 2}) == []


@pytest.mark.parametrize(
    "is_approved,status",
    [(False, "draft"), (True, "draft"), (False, "active")],
)
def test_phase_mutation_requires_approved_active_plan(is_approved, status):
    with pytest.raises(HTTPException) as exc_info:
        _require_approved_plan(SimpleNamespace(is_approved=is_approved, status=status))

    assert exc_info.value.status_code == 409
