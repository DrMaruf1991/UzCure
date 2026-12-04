"""Unit tests for GeneratePlanCommand (Step 18)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.features.plan_generation.domain import GeneratePlanCommand, PlanLanguage


def test_command_minimal_valid():
    cmd = GeneratePlanCommand(
        doctor_id=1,
        clinic_id=1,
        case_history_text="x" * 30,
    )
    assert cmd.output_language is PlanLanguage.UZ
    assert cmd.clinician_override is False
    assert cmd.patient_id is None


def test_command_preserves_exact_case_history_including_outer_whitespace():
    cmd = GeneratePlanCommand(
        doctor_id=1,
        clinic_id=1,
        case_history_text="   " + "x" * 30 + "   ",
    )
    assert cmd.case_history_text == "   " + "x" * 30 + "   "


def test_command_too_short_after_strip():
    with pytest.raises(ValidationError):
        GeneratePlanCommand(
            doctor_id=1,
            clinic_id=1,
            case_history_text="   short   ",
        )


def test_command_preserves_case_beyond_retired_character_limit():
    text = "Recorded clinical context. " * 6000 + "FINAL MEDICATION AND SAFETY FACTS"
    assert len(text) > 50000
    command = GeneratePlanCommand(doctor_id=1, clinic_id=1, case_history_text=text)
    assert command.case_history_text == text


def test_command_extra_field_forbidden():
    with pytest.raises(ValidationError):
        GeneratePlanCommand(
            doctor_id=1,
            clinic_id=1,
            case_history_text="x" * 30,
            extra_field="nope",  # type: ignore[call-arg]
        )


def test_command_frozen_immutable():
    cmd = GeneratePlanCommand(
        doctor_id=1,
        clinic_id=1,
        case_history_text="x" * 30,
    )
    with pytest.raises(ValidationError):
        cmd.doctor_id = 2  # type: ignore[misc]


def test_command_negative_doctor_rejected():
    with pytest.raises(ValidationError):
        GeneratePlanCommand(
            doctor_id=0,
            clinic_id=1,
            case_history_text="x" * 30,
        )


def test_command_invalid_gender():
    with pytest.raises(ValidationError):
        GeneratePlanCommand(
            doctor_id=1,
            clinic_id=1,
            case_history_text="x" * 30,
            patient_gender="other",  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("english", PlanLanguage.EN),
        ("EN", PlanLanguage.EN),
        ("eng", PlanLanguage.EN),
        ("russian", PlanLanguage.RU),
        ("RU", PlanLanguage.RU),
        ("rus", PlanLanguage.RU),
        ("uzbek", PlanLanguage.UZ),
        ("UZ", PlanLanguage.UZ),
        ("o'zbek", PlanLanguage.UZ),
        ("ozbek", PlanLanguage.UZ),
        (None, PlanLanguage.UZ),
        ("", PlanLanguage.UZ),
        ("zzz", PlanLanguage.UZ),
    ],
)
def test_plan_language_from_str(raw, expected):
    assert PlanLanguage.from_str(raw) is expected


def test_plan_language_display_names():
    assert PlanLanguage.EN.display_name == "English"
    assert PlanLanguage.RU.display_name == "Russian"
    assert PlanLanguage.UZ.display_name == "Uzbek"
