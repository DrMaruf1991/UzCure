"""Deterministic, language-independent exercise scheduling.

The LLM emits `frequency` as a localized display label (uz/ru/en free text) and,
separately, the structured `days_per_week` integer (1-7; 7 = daily; null when no
source states it). Only the integer is scheduling truth.

The label is never read. A four-language word-table reader of it lived in
`app/domain/exercise_frequency.py` and filled in values the author never gave
("every other day" -> 4, an unreadable label -> 7); that is a language reader and
a dosing rule written into the engine, and it is gone (SPEC-X8, owner spec
2026-10-04). An exercise with no stated `days_per_week` has no schedule: the review
screen shows the cadence as missing and delivery refuses the plan until the doctor
states it, exactly as it refuses a phase with no stated length.

This module:
  * clamps/normalizes a structured days_per_week value,
  * maps days_per_week -> a canonical set of weekdays so the calendar is
    reproducible.

Pure functions, no DB — unit-tested in isolation and identical on SQLite/Postgres.
"""

from __future__ import annotations

# HOST re-export only: host app/api/endpoints/plan_exercises.py:21 imports parse_days_per_week to read a doctor's
# edited frequency text on a manual draft (host scope, postponed). The generation engine reads only the structured
# `days_per_week` integer and never calls it (tests/independence/test_host_import_contract.py,
# test_engine_never_reads_host_frequency_text).
from app.domain.exercise_frequency import parse_days_per_week  # noqa: E402,F401

# days_per_week -> canonical weekday indices (Mon=0 .. Sun=6), spread across the
# week. Aligned with the scheduler's historical 2x/3x/weekly conventions.
_WEEKDAYS_FOR: dict[int, frozenset[int]] = {
    1: frozenset({0}),
    2: frozenset({1, 4}),
    3: frozenset({0, 2, 4}),
    4: frozenset({0, 2, 4, 6}),
    5: frozenset({0, 1, 2, 3, 4}),
    6: frozenset({0, 1, 2, 3, 4, 5}),
    7: frozenset({0, 1, 2, 3, 4, 5, 6}),
}

CADENCE_NOT_STATED = "phase 1 exercise days per week is required before delivery"


def clamp_days_per_week(value: object) -> int | None:
    """Return an int in [1,7], or None when the value is absent/invalid."""
    try:
        n = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if n < 1 or n > 7:
        return max(1, min(7, n)) if n != 0 else None
    return n


def resolve_days_per_week(days_per_week: object) -> int | None:
    """The stated cadence, or None when it is not stated. Never a default."""
    return clamp_days_per_week(days_per_week)


def weekdays_for_days_per_week(n: int) -> frozenset[int]:
    """Canonical weekday set (Mon=0..Sun=6) for a 1-7 days/week cadence."""
    return _WEEKDAYS_FOR.get(max(1, min(7, int(n))), _WEEKDAYS_FOR[7])


def runs_on(days_per_week: object, weekday: int) -> bool:
    """True if an exercise with this stated cadence runs on the given weekday (0=Mon).

    An unstated cadence has no answer: ValueError, which delivery turns into
    PLAN_NOT_DELIVERABLE so the doctor states it.
    """
    n = resolve_days_per_week(days_per_week)
    if n is None:
        raise ValueError(CADENCE_NOT_STATED)
    return weekday in weekdays_for_days_per_week(n)
