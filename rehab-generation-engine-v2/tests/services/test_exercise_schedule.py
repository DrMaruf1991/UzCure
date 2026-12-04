"""Deterministic, language-independent exercise scheduling — the fix for the clinical
dose-transformation bug where a weekly-dosed exercise ("Haftada 3 marta" /
"3 times per week") was silently scheduled EVERY day.

The cadence is the structured `days_per_week` the author or the doctor states. The
localized `frequency` label is never read for it (SPEC-X8): a weekly label with no
stated integer has no schedule, never a parsed or a daily one.

Pure functions, no DB.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services.exercise_schedule import (
    clamp_days_per_week,
    resolve_days_per_week,
    runs_on,
    weekdays_for_days_per_week,
)

_MON = date(2026, 7, 6)  # a Monday
_WEEK = [date(2026, 7, 6 + i) for i in range(7)]  # Mon..Sun


def _days_scheduled(days_per_week) -> int:
    return sum(1 for d in _WEEK if runs_on(days_per_week, d.weekday()))


# ── clamp ────────────────────────────────────────────────────────────────
def test_clamp():
    assert clamp_days_per_week(3) == 3
    assert clamp_days_per_week("3") == 3
    assert clamp_days_per_week(0) is None
    assert clamp_days_per_week(None) is None
    assert clamp_days_per_week("nope") is None
    assert clamp_days_per_week(9) == 7  # out of range clamps to 7
    assert clamp_days_per_week(-2) == 1


# ── the stated integer is the schedule ────────────────────────────────────
@pytest.mark.parametrize("stated", [1, 2, 3, 4, 5, 6, 7])
def test_stated_days_are_scheduled_exactly(stated):
    # 3/week is scheduled 3/7 days, NOT 7/7 (the bug).
    assert resolve_days_per_week(stated) == stated
    assert _days_scheduled(stated) == stated


def test_an_unstated_cadence_has_no_schedule_and_no_default():
    assert resolve_days_per_week(None) is None
    with pytest.raises(ValueError, match="days per week is required"):
        _days_scheduled(None)


# ── canonical weekday spread is deterministic ─────────────────────────────
def test_weekday_spread():
    assert weekdays_for_days_per_week(3) == frozenset({0, 2, 4})  # Mon/Wed/Fri
    assert weekdays_for_days_per_week(2) == frozenset({1, 4})  # Tue/Fri
    assert weekdays_for_days_per_week(5) == frozenset({0, 1, 2, 3, 4})  # weekdays
    assert weekdays_for_days_per_week(7) == frozenset({0, 1, 2, 3, 4, 5, 6})
    assert len(weekdays_for_days_per_week(4)) == 4


def test_runs_on_specific_days():
    # 3/week -> Mon, Wed, Fri only.
    assert runs_on(3, 0) is True  # Mon
    assert runs_on(3, 1) is False  # Tue
    assert runs_on(3, 2) is True  # Wed
