"""Baseline capture must not contain application-authored clinical rules."""

from app.api.endpoints.baseline import get_checklists
from app.models.baseline_assessment import BaselineAssessment


def test_baseline_checklist_contains_no_hardcoded_clinical_content() -> None:
    assert get_checklists() == {"red_flags": [], "comorbidities": []}


def test_missing_clinician_thresholds_keep_baseline_incomplete() -> None:
    baseline = BaselineAssessment(
        patient_id=1,
        primary_diagnosis="clinician-entered diagnosis",
        functional_level="clinician-entered function",
        red_flags={},
        safety_thresholds=None,
    )

    ready, missing = baseline.is_ready_for_plan()

    assert ready is False
    assert "safety_thresholds" in missing
