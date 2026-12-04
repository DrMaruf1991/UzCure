"""The reminder / missed-dose jobs must respect a medication's start/end window.

Root gap: both jobs selected meds with `filter(is_active).all()` and never read
`PatientMedication.start_date` / `end_date`, so a course with a FUTURE start (not
begun) or a PAST end (already finished) would still be prompted. This pins the
shared window predicate `medication_active_on`.

NOTE (verified): no current write path sets `end_date` or a future `start_date`
(plan_writer sets start_date=now; the create endpoint sets neither; MedicationCreate
has no date fields), so this is defense-in-depth today — foundational for the
med-cadence work, and it can NEVER add a reminder (only suppress out-of-window ones).
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace

from app.services.medication_schedule import medication_active_on

_TODAY = date(2026, 7, 16)


def _med(*, is_active=True, start=None, end=None):
    return SimpleNamespace(is_active=is_active, start_date=start, end_date=end)


def test_active_open_window_reminds():
    assert medication_active_on(_med(), _TODAY) is True


def test_ended_yesterday_is_not_reminded():
    # The finished-course case the jobs previously ignored.
    assert (
        medication_active_on(_med(end=datetime(2026, 7, 15, tzinfo=timezone.utc)), _TODAY) is False
    )


def test_starts_tomorrow_is_not_reminded():
    assert (
        medication_active_on(_med(start=datetime(2026, 7, 17, tzinfo=timezone.utc)), _TODAY)
        is False
    )


def test_within_window_reminds():
    assert (
        medication_active_on(
            _med(
                start=datetime(2026, 7, 1, tzinfo=timezone.utc),
                end=datetime(2026, 7, 31, tzinfo=timezone.utc),
            ),
            _TODAY,
        )
        is True
    )


def test_boundaries_are_inclusive():
    assert (
        medication_active_on(_med(start=datetime(2026, 7, 16, tzinfo=timezone.utc)), _TODAY) is True
    )
    assert (
        medication_active_on(_med(end=datetime(2026, 7, 16, tzinfo=timezone.utc)), _TODAY) is True
    )


def test_inactive_is_never_reminded():
    assert medication_active_on(_med(is_active=False), _TODAY) is False


def test_plain_date_bounds_supported():
    assert medication_active_on(_med(end=date(2026, 7, 15)), _TODAY) is False
    assert medication_active_on(_med(start=date(2026, 7, 1), end=date(2026, 7, 31)), _TODAY) is True


def test_none_med_is_safe():
    assert medication_active_on(None, _TODAY) is False
