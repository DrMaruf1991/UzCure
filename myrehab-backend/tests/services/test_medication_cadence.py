"""The reminder / missed-dose jobs must respect a medication's CADENCE (which days).

Root bug (LIVE): both jobs derived only the times-of-day from `resolve_dose_times`
and fired them EVERY day, with no day-of-week gate. So a course dosed weekly
("once weekly" / "haftada bir marta" / "раз в неделю") or every-other-day was
reminded DAILY — a methotrexate-style dosing hazard.

A weekly count does not identify a weekday; unknown timing requires clinical
configuration. Explicit daily prescriptions remain daily.
"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from app.services.medication_schedule import medication_runs_on

# A fixed Monday to anchor weekday math (2026-07-13 is a Monday).
_MONDAY = date(2026, 7, 13)


def _med(frequency=None, days_per_week=None):
    return SimpleNamespace(frequency=frequency, days_per_week=days_per_week)


def _run_days(med) -> int:
    """How many of the 7 weekdays this med would be reminded on."""
    return sum(1 for d in range(7) if medication_runs_on(med, _MONDAY + timedelta(days=d)))


def test_weekly_med_requires_explicit_weekday():
    assert _run_days(_med(frequency="once weekly")) == 0
    assert _run_days(_med(frequency="once a week")) == 0


def test_weekly_med_multilingual():
    assert _run_days(_med(frequency="haftada bir marta")) == 0  # uz
    assert _run_days(_med(frequency="раз в неделю")) == 0  # ru


def test_daily_med_fires_every_day():
    assert _run_days(_med(frequency="twice a day")) == 7
    assert _run_days(_med(frequency="kuniga 2 marta")) == 7  # uz "2x/day"
    assert _run_days(_med(frequency="once daily")) == 7


def test_every_other_day_is_sub_daily():
    # No recorded first-dose date exists in this fixture; do not invent one.
    assert _run_days(_med(frequency="every other day")) < 7
    assert _run_days(_med(frequency="через день")) < 7  # ru


def test_conflicting_count_requires_configuration_without_inventing_weekdays():
    assert _run_days(_med(frequency="twice a day", days_per_week=1)) == 0


def test_unparseable_cadence_never_becomes_a_daily_prescription():
    assert _run_days(_med(frequency="as directed")) == 0
    assert _run_days(_med(frequency=None)) == 0
