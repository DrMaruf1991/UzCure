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
    # A "daily" label is not a stated cadence (SPEC-X8): the integer is.
    assert a["days_per_week"] == {"state": "missing"}


def test_isometric_hold_without_reps_is_hold_based():
    a = applicability_for_exercise({"sets": 3, "hold_seconds": 30})
    assert a["reps"] == {"state": "not_applicable", "reason": "hold_based"}
    # REWRITTEN (UI-R2): rest is "(if any)" in the schema: a blank the schema allows.
    assert a["rest_seconds"]["state"] == "not_stated_ok"  # three sets, rest unstated


def test_gaps_are_named_not_hidden():
    a = applicability_for_exercise({"reps": 10})
    # REWRITTEN (UI-R2): no engine default stands in for a blank (the
    # "inherited 1 set" was a fixed template value); the schema allows it.
    assert a["sets"] == {"state": "not_stated_ok", "reason": "schema_optional"}
    assert a["rest_seconds"] == {"state": "not_applicable", "reason": "single_set"}
    assert a["days_per_week"] == {"state": "missing"}  # not stated; no scheduler default (SPEC-X8)
    assert a["intensity"] == {"state": "not_stated_ok", "reason": "schema_optional"}  # REWRITTEN (UI-R2)


def test_a_pain_limit_is_the_exercises_own_and_zero_counts_as_stated():
    # Owner decision 3 (2026-10-01): stated when the exercise carries a value,
    # otherwise no entry at all — never inherited, never marked missing.
    assert "stop_if_pain_exceeds" not in applicability_for_exercise({"reps": 5})
    assert applicability_for_exercise({"reps": 5, "stop_if_pain_exceeds": 0})["stop_if_pain_exceeds"] == {"state": "stated"}


def test_a_no_demonstration_item_still_names_its_missing_text_dose():
    # Ledger A06-3: media_state is a media fact, not an item type; it used to
    # mark these "not_applicable / education_item" and hide the gap.
    # REWRITTEN (UI-R2): a schema-allowed blank is `not_stated_ok` - named,
    # never hidden as not_applicable by the media state.
    a = applicability_for_exercise({"duration_minutes": 5, "media_state": "not_required"})
    for f in ("intensity", "progression", "regression"):
        assert a[f] == {"state": "not_stated_ok", "reason": "schema_optional"}


def test_annotate_is_a_copy_and_tolerates_non_plans():
    result = {"phases": [{"phase_number": 1, "exercises": [{"name": "x", "reps": 8}]}]}
    out = annotate_dose_applicability(result)
    assert "dose_applicability" in out["phases"][0]["exercises"][0]
    assert "dose_applicability" not in result["phases"][0]["exercises"][0]
    assert annotate_dose_applicability({"__meta": {}}) == {"__meta": {}}
    assert annotate_dose_applicability({"phases": "nope"}) == {"phases": "nope"}


def test_missing_only_where_the_schema_does_not_allow_the_blank():
    """UI-R2 invariant: `missing` is reserved for a blank the plan cannot be
    delivered with (no amount at all; no days per week - plan_writer refuses an
    unstated cadence). Every other blank is `not_stated_ok`."""
    from app.features.plan_generation.application.review_exercises import exercise_semantics

    blank = applicability_for_exercise({})
    assert {f for f, s in blank.items() if s["state"] == "missing"} == {"reps", "duration_minutes", "days_per_week"}
    full = {"sets": 3, "reps": 8, "days_per_week": 3}
    assert {f for f, s in applicability_for_exercise(full).items() if s["state"] == "missing"} == set()
    [row] = exercise_semantics({"phases": [{"exercises": [{**full, "intensity": "light"}]}]})
    assert row["dose"]["reps"] == {"value": 8, "state": "stated", "unit": "count", "reason": None}
    assert row["dose"]["intensity"] == {"value": "light", "state": "stated", "unit": "text", "reason": None}
    assert row["dose"]["progression"] == {"value": None, "state": "not_stated_ok", "unit": "text",
                                          "reason": "schema_optional"}
    states = {cell["state"] for cell in row["dose"].values()}
    assert states <= {"stated", "missing", "not_applicable", "not_stated_ok"}
