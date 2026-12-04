"""Reminder calendar dates must follow explicit syntax, never weekly guesses."""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.services.medication_schedule import medication_runs_on

START = date(2026, 9, 6)  # Sunday, deliberately not a canonical Monday.


@pytest.mark.parametrize("frequency", ["as directed", None, "once weekly", "haftada bir marta", "раз в неделю", "3 times weekly", "PRN", "every 10 hours"])
def test_unknown_or_unanchored_cadence_never_becomes_daily_or_invented_weekdays(frequency):
    med = SimpleNamespace(frequency=frequency, start_date=None)
    assert not any(medication_runs_on(med, START + timedelta(days=d)) for d in range(14))


@pytest.mark.parametrize("frequency", ["every other day", "через день", "kunora", "кунора"])
def test_alternating_cadence_uses_recorded_anchor_across_week_boundary(frequency):
    med = SimpleNamespace(frequency=frequency, start_date=START)
    assert [d for d in range(15) if medication_runs_on(med, START + timedelta(days=d))] == list(range(0, 15, 2))
    assert not medication_runs_on(med, START - timedelta(days=1))


def test_interval_without_recorded_anchor_requires_configuration():
    assert not medication_runs_on(SimpleNamespace(frequency="every other day", start_date=None), START)


@pytest.mark.parametrize("frequency", ["every 3 days", "каждые 3 дня", "har 3 kunda", "ҳар 3 кунда"])
def test_exact_interval_is_not_replaced_by_weekday_count(frequency):
    med = SimpleNamespace(frequency=frequency, start_date=START)
    assert [d for d in range(15) if medication_runs_on(med, START + timedelta(days=d))] == [0, 3, 6, 9, 12]


@pytest.mark.parametrize("frequency", ["daily", "twice a day", "ежедневно", "kuniga 2 marta", "кунига 2 марта"])
def test_explicit_daily_cadence_stays_daily(frequency):
    med = SimpleNamespace(frequency=frequency, start_date=START)
    assert all(medication_runs_on(med, START + timedelta(days=d)) for d in range(14))


@pytest.mark.parametrize("frequency", ["Monday, Thursday", "понедельник, четверг", "dushanba, payshanba", "душанба, пайшанба"])
def test_explicit_weekdays_are_not_replaced_with_a_canonical_count(frequency):
    med = SimpleNamespace(frequency=frequency, start_date=START)
    assert [d for d in range(7) if medication_runs_on(med, START + timedelta(days=d))] == [1, 4]


@pytest.mark.parametrize("frequency,offset,expected", [("as directed", 0, False), ("every other day", 1, False), ("every other day", 2, True)])
@pytest.mark.parametrize("job_name", ["medication_reminder_job", "missed_dose_notifier_job"])
def test_actual_reminder_scanners_share_exact_calendar_gate(monkeypatch, frequency, offset, expected, job_name):
    import asyncio
    import importlib
    from datetime import datetime, timezone

    from app.models.patient_medication import PatientMedication
    from app.models.patient import Patient
    from app.models.user import User
    from app.services import notification_router

    module = importlib.import_module("app.services." + job_name)
    today = START + timedelta(days=offset)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            minute = 30 if job_name == "missed_dose_notifier_job" else 0
            return datetime(today.year, today.month, today.day, 8, minute, tzinfo=tz or timezone.utc)

    med = SimpleNamespace(id=51, patient_id=61, clinic_id=71, is_active=True, drug_name="Recorded medicine",
                          dose="Recorded dose", dose_times=["08:00"], frequency=frequency, start_date=START, end_date=None)
    patient = SimpleNamespace(id=61, user_id=81, clinic_id=71)
    user = SimpleNamespace(id=81, full_name="Fixture Person", name="Fixture Person")

    class Query:
        def __init__(self, rows):
            self.rows = rows

        def filter(self, *args):
            return self

        def all(self):
            return self.rows

        def first(self):
            return self.rows[0] if self.rows else None

    class DB:
        def query(self, entity):
            return Query({PatientMedication: [med], Patient: [patient], User: [user]}.get(entity, []))

        def commit(self):
            pass

        def close(self):
            pass

    sent = []

    async def notify(*args, **kwargs):
        sent.append((args, kwargs))

    monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(module, "SessionLocal", DB)
    monkeypatch.setattr(notification_router, "notify_async", notify)
    asyncio.run(getattr(module, job_name)())
    assert bool(sent) == expected


def test_finite_calendar_duration_requires_explicit_configuration_and_preserves_source():
    from copy import deepcopy
    from datetime import datetime, timezone
    from app.services.medication_schedule import configure_medication_schedule, medication_schedule_requires_configuration, medication_slots_on
    source = {"duration": "1 month", "time": "with breakfast", "notes": "Original exact note"}
    med = SimpleNamespace(frequency="daily", start_date=START, end_date=None, is_active=True,
                          dose_times=["08:00"], notes="Doctor revised display note",
                          schedule_source_json={"version": 1, "source": deepcopy(source), "configurations": []})
    assert medication_schedule_requires_configuration(med)
    assert medication_slots_on(med, START) == []
    configure_medication_schedule(med, {"start_date": datetime(2026, 9, 6, tzinfo=timezone.utc),
        "end_date": datetime(2026, 10, 5, tzinfo=timezone.utc)}, doctor_id=17)
    assert not medication_schedule_requires_configuration(med)
    assert medication_slots_on(med, START) == ["08:00"]
    assert med.schedule_source_json["source"] == source
    assert med.schedule_source_json["configurations"][-1]["doctor_id"] == 17


def test_clearing_date_requires_explicit_open_course_decision():
    from app.services.medication_schedule import configure_medication_schedule
    med = SimpleNamespace(frequency="daily", start_date=START, end_date=START + timedelta(days=7), dose_times=["08:00"])
    with pytest.raises(ValueError, match="ongoing"):
        configure_medication_schedule(med, {"end_date": None}, doctor_id=17)
    configure_medication_schedule(med, {"course_is_ongoing": True}, doctor_id=17)
    assert med.end_date is None


def test_clock_count_mismatch_cannot_silently_omit_a_dose():
    from app.services.medication_schedule import resolve_dose_times
    assert resolve_dose_times(["08:00"], "twice daily") == []


def test_activation_never_moves_a_doctor_configured_absolute_end_date():
    from datetime import datetime, timezone
    from app.services.medication_schedule import activate_medication_course, configure_medication_schedule
    now = datetime(2026, 9, 10, tzinfo=timezone.utc)
    end = datetime(2026, 9, 20, tzinfo=timezone.utc)
    med = SimpleNamespace(frequency="daily", start_date=datetime(2026, 9, 1, tzinfo=timezone.utc),
                          end_date=None, dose_times=["08:00"])
    configure_medication_schedule(med, {"end_date": end}, doctor_id=17)
    activate_medication_course(med, now)
    # Stored as clinic calendar days: the columns are DATE (register DD-1).
    assert med.start_date == now.date() and med.end_date == end.date()


def test_activation_preserves_explicit_start_and_finite_inclusive_length():
    from datetime import datetime, timezone
    from app.services.medication_schedule import activate_medication_course, configure_medication_schedule
    start = datetime(2026, 9, 1, tzinfo=timezone.utc)
    med = SimpleNamespace(frequency="daily", start_date=start, end_date=start + timedelta(days=6), dose_times=["08:00"])
    activate_medication_course(med, start + timedelta(days=3))
    assert (med.end_date - med.start_date).days == 6
    configure_medication_schedule(med, {"start_date": start + timedelta(days=10)}, doctor_id=17)
    activate_medication_course(med, start + timedelta(days=20))
    assert med.start_date == (start + timedelta(days=10)).date()  # DATE column (DD-1)
    assert (med.end_date - med.start_date).days == 6
