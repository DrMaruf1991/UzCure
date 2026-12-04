"""Medication course bounds are calendar DATES, as the live schema stores them (DD-1).

`alembic/versions/v101_missing_tables.py:183-184` creates
`patient_medications.start_date/end_date` as `DATE`, and staging's catalog says
`date` (fin-E4 Table A). The model declared `DateTime(timezone=True)`, so the
ORM-built test schema stored timestamps while the real one hands back
`datetime.date`. Every reconcile/schedule call then reached
`reanchor_course_window._aware()`, which calls `.tzinfo` on that date: 500.
The fix makes the model and every writer speak clinic-local dates.

No dose, schedule or duration is invented here: every value in these tests is
a course the record itself carries.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import Date, DateTime

from app.models.patient_medication import PatientMedication
from app.services.medication_schedule import (
    activate_medication_course,
    configure_medication_schedule,
)

# 22:30 UTC is 03:30 the next morning in the clinic (UTC+5).
_LATE_EVENING_UTC = datetime(2026, 10, 4, 22, 30, tzinfo=timezone.utc)


def _live_row(start: date | None, end: date | None) -> SimpleNamespace:
    """A pending AI proposal exactly as the live DATE columns return it."""
    return SimpleNamespace(
        start_date=start,
        end_date=end,
        schedule_source_json={"version": 1, "source": {"duration": "7 days"}, "configurations": []},
        frequency="once daily",
        dose_times=["08:00"],
    )


def test_the_model_declares_the_type_the_migrated_schema_has():
    for name in ("start_date", "end_date"):
        column_type = PatientMedication.__table__.c[name].type
        assert isinstance(column_type, Date) and not isinstance(column_type, DateTime), (
            name,
            column_type,
        )


def test_activating_a_course_read_back_as_dates_keeps_its_length():
    row = _live_row(date(2026, 9, 30), date(2026, 10, 6))  # 7 inclusive days
    activate_medication_course(row, _LATE_EVENING_UTC)
    assert row.start_date == date(2026, 10, 5)  # the clinic's calendar day
    assert row.end_date == date(2026, 10, 11)
    assert type(row.start_date) is date and type(row.end_date) is date


def test_a_start_date_change_on_a_date_row_moves_the_window_intact():
    row = _live_row(date(2026, 9, 30), date(2026, 10, 6))
    configure_medication_schedule(
        row, {"start_date": datetime(2026, 10, 10, 9, 0, tzinfo=timezone.utc)}, doctor_id=7
    )
    assert row.start_date == date(2026, 10, 10)
    assert row.end_date == date(2026, 10, 16)


def test_an_explicit_end_before_the_start_is_still_refused_on_dates():
    row = _live_row(date(2026, 10, 5), None)
    with pytest.raises(ValueError):
        configure_medication_schedule(
            row, {"end_date": datetime(2026, 10, 1, tzinfo=timezone.utc)}, doctor_id=7
        )


def test_a_proposed_course_is_anchored_on_the_clinic_calendar():
    from app.services.medication_schedule import proposed_course_window

    # A seven-day course written at 22:30 UTC starts on the clinic's day, not
    # on the UTC date the DATE cast would have kept (one day early).
    assert proposed_course_window(_LATE_EVENING_UTC, 7) == (
        date(2026, 10, 5),
        date(2026, 10, 11),
    )
    assert proposed_course_window(_LATE_EVENING_UTC, None) == (date(2026, 10, 5), None)
    assert proposed_course_window(_LATE_EVENING_UTC, 1) == (date(2026, 10, 5), date(2026, 10, 5))


def test_the_course_window_spans_offsets_zero_to_days_minus_one():
    from app.services.medication_schedule import proposed_course_window

    start, end = proposed_course_window(_LATE_EVENING_UTC, 3)
    assert (end - start) == timedelta(days=2)
