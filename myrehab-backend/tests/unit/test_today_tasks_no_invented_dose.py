from types import SimpleNamespace

from app.api.endpoints.today_tasks import (
    format_duration_or_reps,
    generate_stop_rules_simple,
)


def test_missing_dose_does_not_receive_default_instruction():
    exercise = SimpleNamespace(
        sets=None,
        reps=None,
        hold_seconds=None,
        duration_minutes=None,
    )

    assert format_duration_or_reps(exercise) == ""


def test_stop_rules_only_expose_approved_exercise_precaution():
    assert generate_stop_rules_simple() == []
    assert generate_stop_rules_simple("Clinician-authored precaution") == [
        "Clinician-authored precaution"
    ]
