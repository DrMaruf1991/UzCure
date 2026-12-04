"""An exercise shows a pain limit only when it has its own (owner decision 3, 2026-10-01).

`dose_applicability.stop_if_pain_exceeds` is `stated` when the exercise carries a
value and the key is ABSENT otherwise. Nothing is inherited from plan-level stop
criteria (that section is retired), and no "missing" marker asks the doctor for
a limit the exercise does not have. The doctor's screen renders a pain limit
only where it is stated.
"""

from __future__ import annotations

from app.features.plan_generation.domain.dose_applicability import annotate_dose_applicability


def _plan(*exercises, **plan_keys):
    return {"phases": [{"phase_number": 1, "exercises": list(exercises)}], **plan_keys}


def _applicability(out, index):
    return out["phases"][0]["exercises"][index]["dose_applicability"]


def test_only_an_exercises_own_limit_is_stated_even_beside_legacy_plan_stop_criteria():
    # A result stored before 2026-10-01 may still carry plan stop criteria.
    out = annotate_dose_applicability(
        _plan(
            {"name": "Sit to stand", "sets": 2, "reps": 8},
            {"name": "Bridge", "reps": 10, "stop_if_pain_exceeds": 5},
            {"name": "Wall slide", "reps": 10, "stop_if_pain_exceeds": 0},
            emergency_stop_criteria=["Chest pain"],
        )
    )
    assert "stop_if_pain_exceeds" not in _applicability(out, 0)
    assert "plan_emergency_stop_criteria" not in str(out)
    assert _applicability(out, 1)["stop_if_pain_exceeds"] == {"state": "stated"}
    assert _applicability(out, 2)["stop_if_pain_exceeds"] == {"state": "stated"}


def test_an_exercise_without_its_own_limit_is_not_marked_missing():
    out = annotate_dose_applicability(_plan({"name": "Bridge", "reps": 10}))
    assert "stop_if_pain_exceeds" not in _applicability(out, 0)
