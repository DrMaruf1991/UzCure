"""Re-anchoring a medication course window to the activation moment.

An AI-proposed med is created inactive (pending) with a creation-anchored window.
When the doctor reconciles/activates it — possibly days later — the course must
start NOW and keep its full length. reanchor_course_window shifts [start, end] to
`now`, preserving (end - start); an unbounded course (end None) just starts today.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.medication_schedule import reanchor_course_window

_NOW = datetime(2026, 7, 20, 9, 0, tzinfo=timezone.utc)


def test_finite_course_confirmed_late_gets_full_length():
    # Proposed 5 days ago; 7-day course -> end was creation+7. Confirmed today,
    # the patient must still get the full 7 days from NOW.
    old_start = _NOW - timedelta(days=5)
    end = old_start + timedelta(days=7)
    new_start, new_end = reanchor_course_window(old_start, end, _NOW)
    assert new_start == _NOW
    assert new_end == _NOW + timedelta(days=7)


def test_prompt_confirmation_is_stable():
    # Proposed and confirmed the same moment -> window essentially unchanged.
    end = _NOW + timedelta(days=10)
    new_start, new_end = reanchor_course_window(_NOW, end, _NOW)
    assert new_start == _NOW and new_end == _NOW + timedelta(days=10)


def test_unbounded_course_just_starts_today():
    old_start = _NOW - timedelta(days=3)
    new_start, new_end = reanchor_course_window(old_start, None, _NOW)
    assert new_start == _NOW and new_end is None


def test_naive_stored_datetimes_treated_as_utc():
    old_start = (_NOW - timedelta(days=5)).replace(tzinfo=None)
    end = (_NOW - timedelta(days=5) + timedelta(days=7)).replace(tzinfo=None)
    new_start, new_end = reanchor_course_window(old_start, end, _NOW)
    assert new_start == _NOW
    assert new_end == _NOW + timedelta(days=7)


def test_missing_start_is_left_untouched():
    new_start, new_end = reanchor_course_window(None, None, _NOW)
    assert new_start is None and new_end is None
