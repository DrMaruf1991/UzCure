"""The generation record must never look empty because its query failed."""

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.features.plan_generation.infrastructure import patient_repo
from app.features.plan_generation.infrastructure.patient_repo import (
    SqlPatientRepo,
    _build_clinical_context,
)


@pytest.mark.asyncio
async def test_structured_patient_context_load_failure_is_propagated(monkeypatch) -> None:
    unavailable = RuntimeError("structured context unavailable")
    monkeypatch.setattr(patient_repo, "db_in_thread", AsyncMock(side_effect=unavailable))
    repo = SqlPatientRepo(db=object())

    with pytest.raises(RuntimeError, match="structured context unavailable"):
        await repo._load_extras(patient_id=17, clinic_id=4)


def test_longitudinal_context_preserves_recorded_baseline_and_current_labs() -> None:
    baseline = SimpleNamespace(
        primary_diagnosis="recorded diagnosis",
        functional_level="recorded functional level",
        mobility_status="recorded mobility",
        patient_goals="recorded goal",
        red_flags={"clinician_entered_finding": True},
        safety_thresholds={"clinician_entered_parameter": 17},
    )
    lab = SimpleNamespace(
        test_name="recorded test",
        loinc_code="recorded-code",
        value=12.5,
        unit="recorded-unit",
        reference_min=10,
        reference_max=20,
        is_abnormal=False,
        abnormal_direction=None,
        collected_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
        reported_by="recorded source",
    )

    context = _build_clinical_context(baseline, [lab])

    assert context["functional_level"] == "recorded functional level"
    assert context["patient_goals"] == "recorded goal"
    assert context["red_flags"] == {"clinician_entered_finding": True}
    assert context["safety_thresholds"] == {"clinician_entered_parameter": 17}
    assert context["current_labs"][0]["value"] == "12.5"
    assert context["current_labs"][0]["collected_at"] == "2026-08-01T00:00:00+00:00"


def test_longitudinal_context_includes_response_outcomes_versions_and_support() -> None:
    daily_log = SimpleNamespace(
        log_date=date(2026, 8, 2),
        pain_score=4,
        pain_location="recorded location",
        pain_notes="recorded pain note",
        fatigue_level="recorded fatigue",
        has_swelling=False,
        swelling_location=None,
        felt_safe=True,
        something_wrong=False,
        something_wrong_description=None,
        tasks_assigned=3,
        tasks_completed=2,
        mood_score=7,
        notes="recorded response",
        flare_type=None,
        flare_reason=None,
    )
    outcome = SimpleNamespace(
        assessment_type="recorded assessment",
        assessment_tool="recorded tool",
        score_value=7.0,
        score_max=10.0,
        score_unit="recorded unit",
        body_region="recorded region",
        side="recorded side",
        notes="recorded outcome note",
        assessed_at=datetime(2026, 8, 2, tzinfo=timezone.utc),
    )
    plan = SimpleNamespace(
        version_number=2.0,
        status="active",
        is_current_version=True,
        is_approved=True,
        approved_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
        diagnosis="recorded plan diagnosis",
        diagnosis_stage="recorded stage",
        current_phase_number=2,
        baseline_mobility="recorded plan mobility",
        baseline_pain_score=3,
        baseline_adl_score="recorded ADL",
        baseline_endurance="recorded endurance",
        fall_risk=False,
        osteoporosis_risk=False,
        frailty_risk=False,
        bleeding_risk=False,
        weight_bearing_status="recorded restriction",
        rom_restrictions="recorded ROM restriction",
        activity_precautions="recorded precaution",
        red_flags=["recorded flag"],
        stop_criteria=["recorded stop criterion"],
        emergency_protocol="recorded protocol",
    )
    caregiver = SimpleNamespace(
        relation_type="recorded relation",
        can_view_exercises=True,
        can_receive_alerts=True,
        can_log_exercises=True,
        accepted_at=datetime(2026, 7, 1, tzinfo=timezone.utc),
    )

    context = _build_clinical_context(
        None,
        [],
        daily_logs=[daily_log],
        outcomes=[outcome],
        plans=[plan],
        caregivers=[caregiver],
    )

    assert context["recent_daily_logs"][0]["tasks_completed"] == 2
    assert context["recent_outcomes"][0]["assessment_tool"] == "recorded tool"
    assert context["prior_plan_versions"][0]["version_number"] == 2.0
    assert context["prior_plan_versions"][0]["weight_bearing_status"] == "recorded restriction"
    assert context["caregiver_support"][0]["accepted"] is True


def test_longitudinal_context_includes_cross_role_clinical_observations_without_identity() -> None:
    vital = SimpleNamespace(
        systolic_bp=120,
        diastolic_bp=75,
        heart_rate=68,
        respiratory_rate=14,
        temperature=36.6,
        spo2=98,
        blood_glucose=None,
        weight_kg=70.5,
        height_cm=170,
        position="recorded position",
        is_resting=True,
        notes="recorded vital note",
        recorded_at=datetime(2026, 8, 3, tzinfo=timezone.utc),
    )
    observation = SimpleNamespace(
        observation_date=date(2026, 8, 3),
        observation_text="recorded caregiver observation",
    )
    visit = SimpleNamespace(
        visit_type="recorded visit type",
        scheduled_date=date(2026, 8, 3),
        scheduled_time="09:30",
        status="completed",
        priority="recorded priority",
        notes="recorded nurse note",
        outcome="recorded nurse outcome",
        vitals={"recorded_measurement": "recorded value"},
        completed_at=datetime(2026, 8, 3, 10, 0, tzinfo=timezone.utc),
    )

    context = _build_clinical_context(
        None,
        [],
        vitals=[vital],
        caregiver_observations=[observation],
        nurse_visits=[visit],
    )

    assert context["recent_vitals"][0]["heart_rate"] == 68
    assert context["caregiver_observations"][0]["observation_text"] == (
        "recorded caregiver observation"
    )
    assert context["nurse_visits"][0]["outcome"] == "recorded nurse outcome"
    serialized = str(context)
    assert "patient_name" not in serialized
    assert "patient_address" not in serialized
    assert "assigned_nurse" not in serialized
