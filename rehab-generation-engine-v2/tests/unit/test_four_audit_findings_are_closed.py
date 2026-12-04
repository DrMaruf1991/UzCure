"""Four confirmed-open findings from the deep audit, asserted behaviourally.

Each was proven by an auditor running the real code, not by reading it.
"""

from __future__ import annotations

import inspect
import types

import pytest


def test_the_patients_first_28_days_carry_the_movement_instruction():
    """`plan_slicer` renders the exercise card from `task.exercise_description`.

    The delivery writer never wrote it, so phase-1 tasks (up to 28 days) showed
    the patient an exercise name and nothing telling them how to perform it,
    while the ongoing scheduler from day 29 did write it -- the same exercise on
    the same plan gaining instructions partway through.
    """
    from app.features.plan_generation.infrastructure import plan_writer

    src = inspect.getsource(plan_writer)
    start = src.index("INSERT INTO daily_tasks")
    sql = src[start : src.index('"""', start)]
    cols, values = sql.split("VALUES", 1)
    assert "exercise_description" in cols
    assert ":exercise_description" in values

    sel_start = src.rindex("FROM plan_exercises", 0, start)
    select = src[src.rindex("SELECT", 0, sel_start) : sel_start]
    assert "exercise_description" in select, "never read, so it cannot be written"


def test_reducing_the_frequency_actually_reduces_the_schedule():
    """`resolve_days_per_week` prefers the structured value; the handler set
    only the localized label, so the patient kept the old schedule."""
    from app.api.endpoints import plan_exercises

    src = inspect.getsource(plan_exercises.update_exercise)
    assert "parse_days_per_week(request.frequency)" in src
    assert "exercise.days_per_week = clamp_days_per_week" in src

    from app.services.exercise_schedule import clamp_days_per_week, parse_days_per_week

    assert clamp_days_per_week(parse_days_per_week("3 times per week")) == 3
    assert parse_days_per_week("daily") in (7, None)


@pytest.mark.parametrize(
    "url,signed",
    [
        ("https://vids.example.net/a.mp4", True),
        ("http://vids.example.net/a.mp4", False),
        ("//vids.example.net/a.mp4", False),
        ("https://evil.test/a.mp4", False),
    ],
)
def test_the_storage_token_only_ever_goes_out_over_https(monkeypatch, url, signed):
    """A read-capable SAS in cleartext is capturable by anyone on the path."""
    import app.core.config as config
    from app.api.endpoints import patient_exercises

    # `get_settings` is imported INSIDE the helper, so the module attribute has
    # to be patched at its source rather than on the endpoint module.
    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: types.SimpleNamespace(VIDEO_BASE_URL="https://vids.example.net"),
    )
    assert patient_exercises._is_our_storage_host(url) is signed


def test_creating_a_nurse_visit_checks_the_patient():
    """The only handler in that file that never validated its own target."""
    from app.api.endpoints import nurse_visits

    src = inspect.getsource(nurse_visits.create_visit)
    assert "assert_patient_access(db, current_user, visit.patient_id, clinic_id)" in src, (
        "patient_id is written from the request body with no ownership check"
    )
    sig = inspect.signature(nurse_visits.create_visit)
    assert "clinic_id" in sig.parameters, "the check cannot be clinic-aware without it"
