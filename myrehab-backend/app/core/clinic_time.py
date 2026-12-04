"""Clinic-local time — the single source of truth for "today" in the clinic's timezone.

The app serves Uzbekistan (Asia/Tashkent, GMT+5, no DST) but runs in UTC
containers, so ``date.today()`` / ``datetime.now()`` resolve to the UTC date.
Using those for a clinic-facing "today" rolls the calendar day over at 05:00
Tashkent instead of midnight: a patient opening the app between 00:00 and 05:00
local time sees YESTERDAY's exercise tasks, and completions logged then are
attributed to the wrong day — while their medications (which already compute in
the clinic timezone) correctly show today.

Every "today" in the daily-task / plan-window / streak subsystem MUST come from
here, so the whole app agrees on the calendar day regardless of the server's
timezone. Do not call ``date.today()`` for a clinic-facing day boundary.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

# Uzbekistan observes a single fixed offset (GMT+5, no DST). ZoneInfo is used
# rather than a hardcoded offset so any future tz-database change is honored
# automatically; today it is exactly equivalent to timezone(timedelta(hours=5)).
CLINIC_TZ = ZoneInfo("Asia/Tashkent")


def clinic_now() -> datetime:
    """Current instant as a timezone-aware datetime in the clinic timezone."""
    return datetime.now(CLINIC_TZ)


def clinic_today() -> date:
    """Today's calendar date in the clinic timezone (NOT the server's UTC date)."""
    return datetime.now(CLINIC_TZ).date()


def clinic_date_of(value: datetime | date) -> date:
    """The clinic calendar date of an instant.

    An aware timestamp is converted to the clinic zone first: ``.date()`` on a UTC
    value dates Monday 01:00 Tashkent as Sunday. A naive value is taken as UTC (the
    application writes UTC); a plain date is already a calendar date.
    """
    if not isinstance(value, datetime):
        return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(CLINIC_TZ).date()
