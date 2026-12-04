"""Regressions from real staging cases 2 and 6, captured 2026-09-24.

The fixtures retain the observed numeric fields and canonical string, without
depending on audit files or including the synthetic patient's clinical history.
"""
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.registry_naming import registry_display_name
from app.features.plan_generation.domain.dose_applicability import applicability_for_exercise
from app.features.plan_generation.domain.entities import Exercise
from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
from app.models.exercise_library import ExerciseLibrary


@pytest.mark.parametrize("name", ["Bathing & Hygiene Training", "Dressing Training"])
def test_captured_zero_hold_cannot_hide_an_unstated_dose(name):
    captured = {"name": name, "sets": 1, "reps": None, "duration_minutes": None,
                "hold_seconds": 0, "rest_seconds": None}
    applicability = applicability_for_exercise(captured)
    assert applicability["hold_seconds"] == {"state": "not_applicable", "reason": "no_dose_stated"}
    assert applicability["reps"] == {"state": "missing"}
    assert applicability["duration_minutes"] == {"state": "missing"}


@pytest.mark.parametrize("zero", [0, 0.0, "0", "0.0", " 0 "])
def test_legacy_zero_hold_normalizes_without_losing_valid_zero_instructions(zero):
    exercise = Exercise.model_validate({"name": "Dressing Training", "hold_seconds": zero,
                                        "rest_seconds": 0, "stop_if_pain_exceeds": 0})
    assert exercise.hold_seconds is None
    assert exercise.rest_seconds == 0
    assert exercise.stop_if_pain_exceeds == 0
    projection = applicability_for_exercise(exercise.model_dump())
    assert projection["rest_seconds"] == {"state": "stated"}
    assert projection["stop_if_pain_exceeds"] == {"state": "stated"}


def test_positive_hold_remains_an_explicit_isometric_dose():
    exercise = Exercise(name="Isometric exercise", hold_seconds=30)
    assert exercise.hold_seconds == 30
    assert applicability_for_exercise(exercise.model_dump())["reps"] == {
        "state": "not_applicable", "reason": "hold_based"}


@pytest.mark.parametrize("invalid", [-1, 601, "0 seconds", "10-30"])
def test_invalid_holds_are_rejected_not_silently_converted(invalid):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Exercise(name="Exercise", hold_seconds=invalid)


def test_author_schema_requests_a_positive_hold_or_null():
    alternatives = Exercise.model_json_schema()["properties"]["hold_seconds"]["anyOf"]
    assert next(x for x in alternatives if x["type"] == "integer")["minimum"] == 1
    assert any(x["type"] == "null" for x in alternatives)


def test_live_registry_zero_sentinel_is_not_offered_as_a_hold():
    # Actual ADL_BATHING_001 live-library representation, including string zero.
    row = ExerciseLibrary(exercise_id="ADL_BATHING_001", canonical_name="Bathing and Hygiene Training",
                          default_hold="0", default_sets="1", default_reps="during routine",
                          dosage_ranges={"sets": 1, "reps": "during routine", "hold_seconds": 0,
                                         "rest_seconds": 0, "frequency": "daily"})
    candidate = _row_to_registry(row)
    offered = CandidatePipeline._candidate_row(candidate)
    # The zero sentinel states no hold, so no hold is offered (an unstated value is not sent).
    assert offered.get("default_hold") is None
    assert offered["dosage_ranges"].get("hold_seconds") is None
    assert offered["dosage_ranges"]["rest_seconds"] == 0
    assert row.default_hold == "0"  # read normalization does not mutate stored data
    assert row.dosage_ranges["hold_seconds"] == 0


def test_captured_corrupted_canonical_name_is_not_eligible_for_binding():
    row = SimpleNamespace(canonical_name="Bathing and Hygiene Training",
                          display_name_en="Bathing & Hygiene Training",
                          display_name_uz="Cho\u041a\u00bbmilish va gigiena mashqi")
    assert registry_display_name(row, "uz") is None


def test_valid_authored_translation_wins_over_corrupted_legacy_alias():
    row = SimpleNamespace(display_name_uz="Cho\u041a\u00bbmilish va gigiena mashqi",
                          display_name_uz_latn="Choʻmilish va gigiena mashqi")
    assert registry_display_name(row, "uz") == "Choʻmilish va gigiena mashqi"


@pytest.mark.parametrize("language", ["ru", "uz", "uz-cyrl"])
def test_missing_reviewed_translation_is_unavailable_not_a_generated_substitute(language):
    row = SimpleNamespace(canonical_name="Bridge", display_name_en="Bridge")
    assert registry_display_name(row, language) is None


def test_missing_cyrillic_translation_is_not_transliterated_per_generation():
    row = SimpleNamespace(display_name_uz="Koʻprik", display_name_uz_latn="Koʻprik")
    assert registry_display_name(row, "uz-cyrl") is None
