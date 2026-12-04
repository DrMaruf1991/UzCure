"""Deterministic, multilingual exercise scheduling — the fix for the clinical
dose-transformation bug where a weekly-dosed exercise ("Haftada 3 marta" /
"3 times per week") was silently scheduled EVERY day.

Pure functions, no DB.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services.exercise_schedule import (
    clamp_days_per_week,
    parse_days_per_week,
    resolve_days_per_week,
    runs_on,
    weekdays_for_days_per_week,
)

_MON = date(2026, 7, 6)  # a Monday
_WEEK = [date(2026, 7, 6 + i) for i in range(7)]  # Mon..Sun


def _days_scheduled(days_per_week, frequency) -> int:
    return sum(1 for d in _WEEK if runs_on(days_per_week, frequency, d.weekday()))


# ── clamp ────────────────────────────────────────────────────────────────
def test_clamp():
    assert clamp_days_per_week(3) == 3
    assert clamp_days_per_week("3") == 3
    assert clamp_days_per_week(0) is None
    assert clamp_days_per_week(None) is None
    assert clamp_days_per_week("nope") is None
    assert clamp_days_per_week(9) == 7  # out of range clamps to 7
    assert clamp_days_per_week(-2) == 1


# ── the exact strings that used to break (uz / ru / en weekly) ────────────
@pytest.mark.parametrize(
    "label",
    [
        "Haftada 3 marta",  # uz: 3x/week
        "3 raza v nedelyu",  # ru translit
        "3 раза в неделю",  # ru cyrillic
        "3 times per week",
        "3 times a week",
        "3x/week",
        "3x weekly",
    ],
)
def test_weekly_three_parses_to_3(label):
    assert parse_days_per_week(label) == 3
    # And is scheduled 3/7 days, NOT 7/7 (the bug).
    assert _days_scheduled(None, label) == 3


@pytest.mark.parametrize(
    "label,expected",
    [
        ("Haftada 2 marta", 2),
        ("Twice a week", 2),
        ("2 раза в неделю", 2),
        ("haftada 5 kun", 5),
        ("5 times a week", 5),
    ],
)
def test_weekly_counts(label, expected):
    assert parse_days_per_week(label) == expected
    assert _days_scheduled(None, label) == expected


# ── per-DAY frequencies mean every day (dose count is not a day reduction) ─
@pytest.mark.parametrize(
    "label",
    ["Har kuni", "Kuniga 1 marta", "Kuniga 2 marta", "Kuniga 3 marta",
     "daily", "twice a day", "3 times a day", "ежедневно"],
)
def test_per_day_is_every_day(label):
    assert parse_days_per_week(label) == 7
    assert _days_scheduled(None, label) == 7


# ── named cadences ────────────────────────────────────────────────────────
def test_named_cadences():
    assert parse_days_per_week("weekdays") == 5
    assert parse_days_per_week("ish kunlari") == 5
    assert parse_days_per_week("weekly") == 1
    assert parse_days_per_week("once a week") == 1
    assert parse_days_per_week("haftada bir") == 1
    assert parse_days_per_week("every other day") == 4
    assert parse_days_per_week("kun ora") == 4


def test_unparseable_returns_none():
    assert parse_days_per_week("") is None
    assert parse_days_per_week(None) is None
    assert parse_days_per_week("as needed") is None
    assert parse_days_per_week("qwerty") is None


# ── structured value wins over the label ──────────────────────────────────
def test_structured_days_per_week_wins():
    # Label says daily, structured says 2 -> structured wins (2/7).
    assert resolve_days_per_week(2, "Har kuni") == 2
    assert _days_scheduled(2, "Har kuni") == 2
    # No structured value -> parse the label.
    assert resolve_days_per_week(None, "Haftada 3 marta") == 3
    # Neither -> safe default daily (never leave the patient with no tasks).
    assert resolve_days_per_week(None, "gibberish") == 7


# ── canonical weekday spread is deterministic ─────────────────────────────
def test_weekday_spread():
    assert weekdays_for_days_per_week(3) == frozenset({0, 2, 4})  # Mon/Wed/Fri
    assert weekdays_for_days_per_week(2) == frozenset({1, 4})  # Tue/Fri
    assert weekdays_for_days_per_week(5) == frozenset({0, 1, 2, 3, 4})  # weekdays
    assert weekdays_for_days_per_week(7) == frozenset({0, 1, 2, 3, 4, 5, 6})
    assert len(weekdays_for_days_per_week(4)) == 4


def test_runs_on_specific_days():
    # 3/week -> Mon, Wed, Fri only.
    assert runs_on(3, None, 0) is True  # Mon
    assert runs_on(3, None, 1) is False  # Tue
    assert runs_on(3, None, 2) is True  # Wed
