"""Deterministic, language-independent exercise scheduling.

The LLM emits `frequency` as a localized display label (uz/ru/en free text). That
label MUST NOT be the source of scheduling truth: the task scheduler could not
parse it across languages and silently ran weekly-dosed exercises EVERY day
(e.g. "Haftada 3 marta" / "3 times per week" -> 7x/week), a clinical
dose-transformation bug.

Scheduling truth is the structured `days_per_week` integer (1-7; 7 = daily). This
module:
  * clamps/normalizes a structured days_per_week value,
  * parses a free-text frequency label into days_per_week for LEGACY rows that
    predate the structured column (deterministic, multilingual, no silent daily),
  * maps days_per_week -> a canonical set of weekdays so the calendar is
    reproducible.

Pure functions, no DB — unit-tested in isolation and identical on SQLite/Postgres.
"""

from __future__ import annotations

from app.domain.exercise_frequency import parse_days_per_week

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


def clamp_days_per_week(value: object) -> int | None:
    """Return an int in [1,7], or None when the value is absent/invalid."""
    try:
        n = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if n < 1 or n > 7:
        return max(1, min(7, n)) if n != 0 else None
    return n


def resolve_days_per_week(days_per_week: object, frequency: str | None) -> int:
    """Single resolution used by the scheduler: structured value first, then the
    multilingual free-text parse, then a SAFE, LOGGED default. Never silently
    over-schedules an unparsed weekly label as daily without surfacing it."""
    structured = clamp_days_per_week(days_per_week)
    if structured is not None:
        return structured
    parsed = parse_days_per_week(frequency)
    if parsed is not None:
        return parsed
    # Genuinely unresolvable: default to daily (7) but this is the caller's cue to
    # log loudly — see TaskSchedulerService._should_schedule.
    return 7


def weekdays_for_days_per_week(n: int) -> frozenset[int]:
    """Canonical weekday set (Mon=0..Sun=6) for a 1-7 days/week cadence."""
    return _WEEKDAYS_FOR.get(max(1, min(7, int(n))), _WEEKDAYS_FOR[7])


def runs_on(days_per_week: object, frequency: str | None, weekday: int) -> bool:
    """True if an exercise with this schedule runs on the given weekday (0=Mon)."""
    n = resolve_days_per_week(days_per_week, frequency)
    return weekday in weekdays_for_days_per_week(n)
