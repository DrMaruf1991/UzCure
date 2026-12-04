from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints import feedback_processing
from app.api.endpoints.feedback_processing import (
    AdjustmentType,
    DailyFeedbackInput,
    FatigueLevel,
    analyze_feedback,
)


def _feedback(**overrides):
    values = {
        "plan_id": 7,
        "session_date": "2026-08-18",
        "tasks_attempted": 4,
        "tasks_completed": 4,
    }
    values.update(overrides)
    return DailyFeedbackInput(**values)


def test_feedback_never_changes_prescription_without_approved_policy():
    result = analyze_feedback(
        _feedback(
            pain_score_during=10,
            pain_score_after=10,
            fatigue_level=FatigueLevel.SEVERE,
            chest_discomfort=True,
            dizziness=True,
            fell=True,
            injury_occurred=True,
            tasks_completed=0,
        )
    )

    assert result.adjustment_type == AdjustmentType.DOCTOR_REVIEW
    assert result.needs_doctor_review is True
    assert result.needs_immediate_attention is False
    assert result.specific_adjustments == {}
    assert result.next_session_intensity == "maintain"
    assert result.next_session_volume_change == "maintain"
    assert "automatic treatment change" in result.patient_message.lower()


def test_good_feedback_never_auto_progresses_prescription():
    result = analyze_feedback(
        _feedback(
            pain_score_after=1,
            fatigue_level=FatigueLevel.NONE,
            overall_difficulty=1,
        )
    )

    assert result.adjustment_type == AdjustmentType.MAINTAIN
    assert result.needs_doctor_review is False
    assert result.next_session_intensity == "maintain"
    assert result.next_session_volume_change == "maintain"


def test_non_patient_role_cannot_submit_patient_feedback():
    app = FastAPI()
    app.include_router(feedback_processing.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=10, role="doctor"
    )
    app.dependency_overrides[get_current_clinic_id] = lambda: 3
    app.dependency_overrides[feedback_processing.get_db] = lambda: MagicMock()

    response = TestClient(app).post(
        "/api/feedback/process",
        json={
            "plan_id": 7,
            "session_date": "2026-08-18",
            "tasks_attempted": 1,
            "tasks_completed": 1,
        },
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "patient access required"


def test_feedback_trends_do_not_infer_clinical_direction(monkeypatch):
    plan = SimpleNamespace(id=7, patient_id=20, clinic_id=3)
    logs = [
        SimpleNamespace(
            pain_score=9,
            tasks_completed=1,
            tasks_assigned=4,
            fatigue_level="severe",
            auto_regression_triggered=False,
            something_wrong=False,
            alert_triggered=False,
            felt_safe=True,
        ),
        SimpleNamespace(
            pain_score=1,
            tasks_completed=4,
            tasks_assigned=4,
            fatigue_level="none",
            auto_regression_triggered=False,
            something_wrong=False,
            alert_triggered=False,
            felt_safe=True,
        ),
    ]
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = plan
    db.query.return_value.filter.return_value.all.return_value = logs
    monkeypatch.setattr(feedback_processing, "assert_patient_access", lambda *a, **k: None)

    result = feedback_processing.get_feedback_trends(
        plan_id=7,
        db=db,
        current_user=SimpleNamespace(id=10, role="doctor"),
        clinic_id=3,
    )

    assert result["pain_trend"] == "clinician_review_required"
    assert result["completion_trend"] == "clinician_review_required"
    assert result["fatigue_trend"] == "clinician_review_required"
    assert "no approved trend evaluation policy" in result["recommendation"]
