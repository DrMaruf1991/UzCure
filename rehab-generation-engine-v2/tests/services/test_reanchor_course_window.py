"""Re-anchoring a medication course window to the activation moment.

An AI-proposed med is created inactive (pending) with a creation-anchored window.
When the doctor reconciles/activates it — possibly days later — the course must
start on the activation day and keep its full length. The bounds are clinic
calendar DATES (the columns are DATE, register DD-1): reanchor_course_window
shifts [start, end] to the clinic day of `now`, preserving (end - start); an
unbounded course (end None) just starts today.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.services.medication_schedule import reanchor_course_window

_NOW = datetime(2026, 7, 20, 9, 0, tzinfo=timezone.utc)
_TODAY = date(2026, 7, 20)  # 14:00 in the clinic (UTC+5)


def test_finite_course_confirmed_late_gets_full_length():
    # Proposed 5 days ago; end was creation+7. Confirmed today, the patient
    # must still get the full window from today.
    old_start = _TODAY - timedelta(days=5)
    end = old_start + timedelta(days=7)
    new_start, new_end = reanchor_course_window(old_start, end, _NOW)
    assert new_start == _TODAY
    assert new_end == _TODAY + timedelta(days=7)


def test_prompt_confirmation_is_stable():
    end = _TODAY + timedelta(days=10)
    new_start, new_end = reanchor_course_window(_TODAY, end, _NOW)
    assert new_start == _TODAY and new_end == _TODAY + timedelta(days=10)


def test_unbounded_course_just_starts_today():
    new_start, new_end = reanchor_course_window(_TODAY - timedelta(days=3), None, _NOW)
    assert new_start == _TODAY and new_end is None


def test_aware_datetimes_are_read_on_the_clinic_calendar():
    # 22:00 UTC on the 14th is already the 15th in the clinic.
    old_start = datetime(2026, 7, 14, 22, 0, tzinfo=timezone.utc)
    end = datetime(2026, 7, 21, 22, 0, tzinfo=timezone.utc)
    new_start, new_end = reanchor_course_window(old_start, end, _NOW)
    assert new_start == _TODAY
    assert new_end == _TODAY + timedelta(days=7)


def test_missing_start_is_left_untouched():
    new_start, new_end = reanchor_course_window(None, None, _NOW)
    assert new_start is None and new_end is None
