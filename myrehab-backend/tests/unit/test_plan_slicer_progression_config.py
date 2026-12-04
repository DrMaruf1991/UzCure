from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from app.core.clinic_time import clinic_today
from app.models.plan_visibility import PlanVisibilityRule
from app.services.plan_slicer import PlanSlicer


def _slicer(plan, visibility):
    slicer = PlanSlicer(Mock())
    slicer._get_active_plan_and_rules = Mock(return_value=(plan, visibility))
    return slicer


def test_phase_unlock_requires_explicit_phase_identity():
    plan = SimpleNamespace(current_phase_number=None, total_phases=None)
    result = _slicer(plan, SimpleNamespace()).check_phase_unlock(1)

    assert result == {"eligible": False, "reason": "Clinician phase configuration required"}


def test_phase_unlock_does_not_execute_legacy_visibility_thresholds():
    plan = SimpleNamespace(
        id=7,
        current_phase_number=1,
        total_phases=2,
        actual_start_date=None,
    )
    visibility = SimpleNamespace(
        min_days_in_phase=1,
        min_adherence_to_unlock=0,
        auto_lock_on_red_flag=False,
        require_doctor_approval=False,
    )
    db = Mock()
    slicer = PlanSlicer(db)
    slicer._get_active_plan_and_rules = Mock(return_value=(plan, visibility))

    result = slicer.check_phase_unlock(1)

    assert result == {
        "eligible": False,
        "needs_doctor_approval": True,
        "reason": "Clinician review required; no approved structured phase evaluation policy is configured.",
        "current_phase": 1,
        "next_phase": 2,
    }
    db.query.assert_not_called()


def test_visibility_model_has_no_invented_progression_defaults():
    assert PlanVisibilityRule.min_days_in_phase.default is None
    assert PlanVisibilityRule.min_adherence_to_unlock.default is None


def test_recalibration_does_not_invent_pain_threshold(monkeypatch):
    from app.services import safety_monitor

    db = Mock()
    db.query.return_value.filter.return_value.all.return_value = [
        SimpleNamespace(
            scheduled_date=clinic_today() - timedelta(days=1),
            pain_level_after=10,
            red_flag_triggered=False,
            clinician_reviewed_at=None,
        ),
    ]
    monkeypatch.setattr(safety_monitor, "patient_plan_pain_threshold", lambda *_: None)

    result = PlanSlicer(db).get_execution_hold(1, SimpleNamespace(id=7))

    assert result == {"hold": False, "reason": None, "alerts": []}


def test_recalibration_uses_patient_plan_pain_threshold(monkeypatch):
    from app.services import safety_monitor

    db = Mock()
    db.query.return_value.filter.return_value.all.return_value = [
        SimpleNamespace(
            scheduled_date=clinic_today() - timedelta(days=1),
            pain_level_after=6,
            red_flag_triggered=False,
            clinician_reviewed_at=None,
        ),
    ]
    monkeypatch.setattr(safety_monitor, "patient_plan_pain_threshold", lambda *_: 5)

    result = PlanSlicer(db).get_execution_hold(1, SimpleNamespace(id=7))

    assert result["hold"] is True
    assert result["alerts"][0]["type"] == "pain_over_plan_threshold"
    assert result["alerts"][0]["threshold"] == 5


def test_execution_hold_keeps_older_unreviewed_task_flag_active(monkeypatch):
    from app.services import safety_monitor

    db = Mock()
    db.query.return_value.filter.return_value.all.return_value = [
        SimpleNamespace(
            scheduled_date=clinic_today() - timedelta(days=3),
            pain_level_after=None,
            red_flag_triggered=True,
            clinician_reviewed_at=None,
        ),
    ]
    monkeypatch.setattr(safety_monitor, "patient_plan_pain_threshold", lambda *_: None)

    result = PlanSlicer(db).get_execution_hold(1, SimpleNamespace(id=7))

    assert result["hold"] is True
    assert result["alerts"][0]["type"] == "red_flag"
    assert "unresolved" in result["reason"]


def test_latest_safety_review_exposes_only_recorded_clinician_disposition():
    reviewed_at = datetime(2026, 8, 18, tzinfo=timezone.utc)
    db = Mock()
    db.query.return_value.filter.return_value.order_by.return_value.first.return_value = (
        SimpleNamespace(
            id=91,
            clinician_review_disposition="continue_current_plan",
            clinician_reviewed_at=reviewed_at,
        )
    )

    result = PlanSlicer(db)._latest_safety_review(1, 7)

    assert result == {
        "task_id": 91,
        "disposition": "continue_current_plan",
        "reviewed_at": "2026-08-18T00:00:00+00:00",
    }
