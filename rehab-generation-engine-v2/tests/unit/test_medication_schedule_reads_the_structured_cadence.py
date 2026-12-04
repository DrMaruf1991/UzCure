"""BLK-1 (2026-10-10): the structured cadence a doctor reviewed is the operative schedule.

Reproduction (final audit, Opus continuing the Astra role): a medicine edited to every 2 days kept
the wording "once daily" beside interval_days=2, and the patient calendar scheduled the off-day,
because _medication_cadence read only the free-text frequency.
"""

from datetime import date, timedelta
from types import SimpleNamespace

from app.services.medication_schedule import medication_is_as_needed, medication_runs_on

START = date(2026, 10, 1)


def _med(frequency, source=None, configurations=()):
    document = None if source is None else {"version": 1, "source": source, "configurations": list(configurations)}
    return SimpleNamespace(frequency=frequency, days_per_week=None, start_date=START,
                           schedule_source_json=document, dose_times=["08:00"])


def test_an_every_two_days_edit_never_schedules_the_off_day():
    med = _med("once daily", {"frequency": "once daily", "interval_days": 2})
    assert medication_runs_on(med, START)
    assert not medication_runs_on(med, START + timedelta(days=1)), "the off-day was scheduled"
    assert medication_runs_on(med, START + timedelta(days=2))


def test_structured_weekdays_are_the_schedule():
    med = _med("once daily", {"frequency": "once daily", "weekdays": [1, 3]})  # Mon, Wed
    days = [START + timedelta(days=i) for i in range(7)]
    assert {d.isoweekday() for d in days if medication_runs_on(med, d)} == {1, 3}


def test_contradictory_structured_timing_schedules_nothing():
    med = _med("once daily", {"interval_days": 2, "weekdays": [1]})
    assert not any(medication_runs_on(med, START + timedelta(days=i)) for i in range(7))


def test_structured_as_needed_is_prn_even_if_the_wording_is_daily():
    med = _med("once daily", {"frequency": "once daily", "as_needed": True})
    med.dose_times = None
    assert medication_is_as_needed(med)
    assert not medication_runs_on(med, START)


def test_a_legacy_row_without_structured_fields_keeps_its_wording():
    med = _med("every other day", {"frequency": "every other day"})
    assert medication_runs_on(med, START) and not medication_runs_on(med, START + timedelta(days=1))


def test_a_later_doctor_frequency_configuration_wins_over_the_generated_structure():
    med = _med("once daily", {"frequency": "every other day", "interval_days": 2},
               configurations=[{"doctor_id": 1, "changes": {"frequency": "once daily"}}])
    assert medication_runs_on(med, START + timedelta(days=1))
