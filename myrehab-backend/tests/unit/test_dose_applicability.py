"""Each dose field's absence is classified, not left blank."""
from app.features.plan_generation.domain.dose_applicability import (
    DOSE_FIELDS,
    annotate_dose_applicability,
    applicability_for_exercise,
)


def test_dynamic_repetition_exercise_rules_out_hold_and_duration():
    ex = {"sets": 3, "reps": 8, "rest_seconds": 60, "days_per_week": 6, "stop_if_pain_exceeds": 4,
          "intensity": "light", "progression": "lower chair", "regression": "arm support"}
    a = applicability_for_exercise(ex)
    assert set(a) == set(DOSE_FIELDS)
    assert a["hold_seconds"] == {"state": "not_applicable", "reason": "repetition_based"}
    assert a["duration_minutes"] == {"state": "not_applicable", "reason": "repetition_based"}
    assert all(a[f]["state"] == "stated" for f in ("sets", "reps", "rest_seconds", "days_per_week", "stop_if_pain_exceeds", "intensity", "progression", "regression"))


def test_time_based_walk_rules_out_sets_reps_hold_rest():
    a = applicability_for_exercise({"duration_minutes": 20, "frequency": "daily"})
    for f in ("sets", "reps", "hold_seconds", "rest_seconds"):
        assert a[f] == {"state": "not_applicable", "reason": "time_based"}, f
    assert a["days_per_week"] == {"state": "inherited", "value": 7, "source": "frequency_label"}


def test_isometric_hold_without_reps_is_hold_based():
    a = applicability_for_exercise({"sets": 3, "hold_seconds": 30})
    assert a["reps"] == {"state": "not_applicable", "reason": "hold_based"}
    assert a["rest_seconds"]["state"] == "missing"  # three sets, rest unstated


def test_gaps_are_named_not_hidden():
    a = applicability_for_exercise({"reps": 10})
    assert a["sets"] == {"state": "inherited", "value": 1, "source": "single_set_default"}
    assert a["rest_seconds"] == {"state": "not_applicable", "reason": "single_set"}
    assert a["days_per_week"] == {"state": "inherited", "value": 7, "source": "scheduler_daily_default"}
    assert a["intensity"] == {"state": "missing"}


def test_a_pain_limit_is_the_exercises_own_and_zero_counts_as_stated():
    # Owner decision 3 (2026-10-01): stated when the exercise carries a value,
    # otherwise no entry at all — never inherited, never marked missing.
    assert "stop_if_pain_exceeds" not in applicability_for_exercise({"reps": 5})
    assert applicability_for_exercise({"reps": 5, "stop_if_pain_exceeds": 0})["stop_if_pain_exceeds"] == {"state": "stated"}


def test_education_item_needs_no_intensity_or_progression():
    a = applicability_for_exercise({"duration_minutes": 5, "media_state": "not_required"})
    for f in ("intensity", "progression", "regression"):
        assert a[f] == {"state": "not_applicable", "reason": "education_item"}


def test_annotate_is_a_copy_and_tolerates_non_plans():
    result = {"phases": [{"phase_number": 1, "exercises": [{"name": "x", "reps": 8}]}]}
    out = annotate_dose_applicability(result)
    assert "dose_applicability" in out["phases"][0]["exercises"][0]
    assert "dose_applicability" not in result["phases"][0]["exercises"][0]
    assert annotate_dose_applicability({"__meta": {}}) == {"__meta": {}}
    assert annotate_dose_applicability({"phases": "nope"}) == {"phases": "nope"}
