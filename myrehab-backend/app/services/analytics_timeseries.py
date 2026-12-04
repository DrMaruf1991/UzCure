"""Weekly time-series bucketing for dashboard analytics.

Pure, DB-agnostic helpers: an endpoint queries the raw timestamps it cares about
(User.created_at, Patient.enrolled_at, PlanGenerationJob.created_at, ...) and these
functions bucket them into the last N calendar weeks. Kept pure so the bucketing is
unit-tested without a database and behaves identically on SQLite (tests) and
Postgres (prod) - no `date_trunc` dialect dependency.

Time contract (backend-o4-analytics-week-starts-timezone):
- A week runs from Monday 00:00 in the REPORTING zone, the clinic zone Asia/Tashkent
  (app/core/clinic_time.py), the same calendar every clinic-facing "today" uses.
  Buckets used to start Monday 00:00 UTC, which put Monday 00:00-05:00 Tashkent
  activity in the previous week.
- Aware timestamps compare as instants. A naive timestamp is read in `naive_zone`,
  the zone it was written in: for Postgres `timestamp without time zone` columns the
  database session TimeZone (app/core/db_time.py), for SQLite UTC.
- Responses carry `week_starts` (each bucket's local Monday, ISO date) and
  `time_zone`, so clients localise the axis instead of parsing English labels.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone, tzinfo

from app.core.clinic_time import CLINIC_TZ

REPORTING_TZ = CLINIC_TZ
REPORTING_TZ_NAME = "Asia/Tashkent"


def week_starts(now: datetime, weeks: int, zone: tzinfo = REPORTING_TZ) -> list[datetime]:
    """Monday 00:00 in `zone` of each of the last `weeks` weeks, oldest first (inclusive
    of the current week), as aware datetimes in `zone`."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(zone)
    monday = (local - timedelta(days=local.weekday())).date()
    return [
        datetime.combine(monday - timedelta(weeks=(weeks - 1 - i)), datetime.min.time(), zone)
        for i in range(weeks)
    ]


def bucket_counts(
    timestamps: list[datetime | None],
    starts: list[datetime],
    naive_zone: tzinfo = timezone.utc,
) -> list[int]:
    """Count timestamps into the week buckets defined by `starts` (ascending).
    A timestamp lands in the latest bucket whose start it is >=; anything before
    the first bucket is ignored. Naive timestamps are read in `naive_zone`."""
    counts = [0] * len(starts)
    for ts in timestamps:
        if ts is None:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=naive_zone)
        for i in range(len(starts) - 1, -1, -1):
            if ts >= starts[i]:
                counts[i] += 1
                break
    return counts


def week_start_dates(starts: list[datetime]) -> list[date]:
    """Each bucket's local Monday as a calendar date (ISO `YYYY-MM-DD` on the wire)."""
    return [s.date() for s in starts]


def week_labels(starts: list[datetime]) -> list[str]:
    """Short English labels kept for existing clients, e.g. 'Apr 20'. Prefer week_starts."""
    return [s.strftime("%b %d") for s in starts]


def clamp_weeks(weeks: int, lo: int = 4, hi: int = 26) -> int:
    return max(lo, min(int(weeks), hi))
