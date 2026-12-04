"""Weekly analytics bucketing (pure, no DB) — powers the admin + clinic-admin
dashboard trend charts. Real timestamps in → correct per-week counts out."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.services.analytics_timeseries import (
    bucket_counts,
    clamp_weeks,
    week_labels,
    week_start_dates,
    week_starts,
)

TASHKENT = ZoneInfo("Asia/Tashkent")

_NOW = datetime(2026, 7, 8, 15, 0, tzinfo=timezone.utc)  # a Wednesday


def test_week_starts_are_mondays_oldest_first():
    starts = week_starts(_NOW, 4)
    assert len(starts) == 4
    assert all(s.weekday() == 0 for s in starts)  # Monday
    assert all(s.hour == 0 and s.minute == 0 for s in starts)
    # Changed 2026-09-17 (backend-o4-analytics-week-starts-timezone): Monday 00:00 in
    # the clinic zone, not UTC.
    assert all(s.utcoffset() == timedelta(hours=5) for s in starts)
    assert starts == sorted(starts)  # ascending
    # exactly one week apart
    for a, b in zip(starts, starts[1:]):
        assert (b - a) == timedelta(weeks=1)


def test_bucket_counts_places_timestamps_in_right_week():
    starts = week_starts(_NOW, 4)  # 4 weekly buckets ending this week
    # 2 events this week, 1 last week, 1 before the window (ignored)
    ts = [
        _NOW,  # current week
        _NOW - timedelta(hours=2),  # current week
        starts[2] + timedelta(days=1),  # week index 2
        starts[0] - timedelta(days=3),  # before window -> ignored
    ]
    counts = bucket_counts(ts, starts)
    assert counts[-1] == 2  # current week
    assert counts[2] == 1
    assert sum(counts) == 3  # the pre-window event dropped


def test_bucket_counts_handles_naive_and_none():
    starts = week_starts(_NOW, 3)
    ts = [None, _NOW.replace(tzinfo=None)]  # naive treated as UTC, None skipped
    counts = bucket_counts(ts, starts)
    assert counts[-1] == 1 and sum(counts) == 1


def test_week_labels_and_clamp():
    starts = week_starts(_NOW, 2)
    labels = week_labels(starts)
    assert len(labels) == 2 and all(isinstance(x, str) and x for x in labels)
    assert clamp_weeks(1) == 4  # floor
    assert clamp_weeks(999) == 26  # ceil
    assert clamp_weeks(12) == 12


def test_a_monday_morning_in_tashkent_is_this_week_not_last():
    """Sunday 20:00 UTC is Monday 01:00 in Tashkent: the clinic's new week."""
    now = datetime(2026, 9, 16, 9, 0, tzinfo=timezone.utc)  # Wednesday
    starts = week_starts(now, 2)
    assert week_start_dates(starts) == [date(2026, 9, 7), date(2026, 9, 14)]
    sunday_evening_utc = datetime(2026, 9, 13, 20, 0, tzinfo=timezone.utc)
    sunday_night_local = datetime(2026, 9, 13, 23, 0, tzinfo=TASHKENT)
    assert bucket_counts([sunday_evening_utc], starts) == [0, 1]
    assert bucket_counts([sunday_night_local], starts) == [1, 0]


def test_naive_values_are_read_in_the_zone_they_were_written_in():
    """A Postgres naive column holds the session TimeZone's wall time."""
    now = datetime(2026, 9, 16, 9, 0, tzinfo=timezone.utc)
    starts = week_starts(now, 2)
    # Written at Sunday 20:00 UTC on an Asia/Tashkent session -> stored Monday 01:00.
    stored_on_tashkent_session = datetime(2026, 9, 14, 1, 0)
    assert bucket_counts([stored_on_tashkent_session], starts, TASHKENT) == [0, 1]
    # Written at Sunday 18:00 UTC on a UTC session -> stored Sunday 18:00 (Sunday 23:00 local).
    stored_on_utc_session = datetime(2026, 9, 13, 18, 0)
    assert bucket_counts([stored_on_utc_session], starts, timezone.utc) == [1, 0]


def test_week_start_dates_follow_the_local_calendar_across_the_utc_date_line():
    # Monday 02:00 Tashkent is still Sunday in UTC; the bucket's date is the local Monday.
    now = datetime(2026, 9, 13, 21, 0, tzinfo=timezone.utc)
    assert week_start_dates(week_starts(now, 1)) == [date(2026, 9, 14)]
