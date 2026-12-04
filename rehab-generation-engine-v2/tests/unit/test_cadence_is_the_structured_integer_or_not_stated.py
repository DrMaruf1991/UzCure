"""SPEC-X8: how many days a week an exercise runs is the integer the author states, or it is not stated.

`app/domain/exercise_frequency.py` read the localized `frequency` label with four-language word tables
(daily / alternate / weekday tokens, numerals one..eight in en/ru/uz/uz-Cyrl, week and day unit stems) and
filled a value the author never gave: "every other day" became 4 ("every-other-day ~ 3-4/week; 4 keeps it
non-under-dosed"), an unreadable label became the scheduler's 7. Those are a language reader and a dosing
rule written into the engine (owner spec 2026-10-04).

The author already emits the structured integer (`Exercise.days_per_week`, 1-7, null when no source states
it). It is now the only source: the review projection says "missing" when it is absent, the patient row
carries null, and delivery refuses an exercise with no stated cadence exactly as it refuses a phase with no
stated length (409 PLAN_NOT_DELIVERABLE), so the doctor states it instead of the server inventing it.
"""
from __future__ import annotations

import importlib.util

import pytest

from app.features.plan_generation.application.patient_projection import patient_exercise_row
from app.features.plan_generation.domain.dose_applicability import applicability_for_exercise

PROSE_ONLY = ("3 times per week", "every other day", "haftada uch marta", "через день", "daily", "")


def _row(exercise):
    return patient_exercise_row(
        exercise, phase_number=1, ex_index=0, exercise_id="EX-1", video_url=None, thumbnail_url=None,
        video_source=None,
    )


@pytest.mark.parametrize("label", PROSE_ONLY)
def test_review_projection_states_not_stated_when_the_integer_is_absent(label):
    assert applicability_for_exercise({"sets": 2, "reps": 8, "frequency": label})["days_per_week"] == {
        "state": "missing"
    }


def test_review_projection_reads_the_stated_integer():
    assert applicability_for_exercise({"days_per_week": 3, "frequency": "daily"})["days_per_week"] == {
        "state": "stated"
    }


@pytest.mark.parametrize("label", PROSE_ONLY)
def test_patient_row_never_derives_a_cadence_from_the_label(label):
    assert _row({"name": "Walk", "frequency": label})["days_per_week"] is None


def test_patient_row_carries_the_stated_integer_whatever_the_label_says():
    assert _row({"name": "Walk", "frequency": "every day", "days_per_week": 3})["days_per_week"] == 3


def test_the_scheduler_reads_only_the_integer():
    from app.services.exercise_schedule import resolve_days_per_week, runs_on

    assert resolve_days_per_week(3) == 3
    assert resolve_days_per_week(None) is None
    assert [d for d in range(7) if runs_on(3, d)] == [0, 2, 4]
    with pytest.raises(ValueError, match="days per week"):
        runs_on(None, 0)


def test_the_engine_never_reads_the_host_frequency_word_tables():
    """The word tables are host-only (host plan_exercises.py:21 reads a doctor's edited text on a manual draft); the
    engine's cadence is the structured integer. Removing the host module broke the assembled backend (host import
    contract, 2026-10-05), so the invariant is that no generation module reaches it."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "app" / "features" / "plan_generation"
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "exercise_frequency" not in text and "parse_days_per_week" not in text, path
