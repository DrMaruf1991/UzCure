"""Reading `timestamp without time zone` columns as real instants.

A naive Postgres column holds the wall-clock time of the DATABASE SESSION's TimeZone
at the moment of the write: the application writes aware datetimes (and server
defaults use now()), and Postgres converts both into the session zone before dropping
the offset. The local stack and the test database run `TimeZone = Asia/Tashkent`, so a
row written at 09:51Z is stored as 14:51. Treating that value as UTC (the previous
`replace(tzinfo=utc)`) puts it five hours late.

The contract: a naive value read from Postgres is interpreted in the session TimeZone
the value came from; SQLite (tests) has no session zone and stores what it was given,
which is UTC. `session_time_zone(db)` asks the connection, so no deployment setting has
to agree with the database for timestamps to be right.
"""

from __future__ import annotations

from datetime import datetime, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.orm import Session


def session_time_zone(db: Session) -> tzinfo:
    """The zone naive timestamp values on this session's connection are written in."""
    bind = db.get_bind()
    if bind.dialect.name != "postgresql":
        return timezone.utc
    name = db.execute(text("SELECT current_setting('TimeZone')")).scalar()
    return zone_named(name)


def zone_named(name: str | None) -> tzinfo:
    clean = (name or "").strip()
    if not clean or clean.upper() in {"UTC", "GMT", "ETC/UTC", "Z", "ZULU", "UCT"}:
        return timezone.utc
    try:
        return ZoneInfo(clean)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        # A POSIX-style or offset zone ("+05", "<+05>-05") has no tz-database entry.
        # Refuse rather than silently read every timestamp in the wrong zone.
        raise ValueError(f"unsupported database TimeZone {clean!r}") from exc


def as_utc(value: datetime | None, naive_zone: tzinfo) -> datetime | None:
    """An aware UTC instant: naive values are read in `naive_zone`, aware ones converted."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=naive_zone)
    return value.astimezone(timezone.utc)


def to_naive_in(value: datetime, naive_zone: tzinfo) -> datetime:
    """A bound for comparing against a naive column: the instant's wall time in `naive_zone`."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(naive_zone).replace(tzinfo=None)
