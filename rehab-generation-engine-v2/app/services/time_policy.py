"""Per-user timezone resolution for notification scheduling (v1096, spec §7).

Before this module, quiet hours were evaluated against a module-level
``ZoneInfo("Asia/Tashkent")`` in ``notification_router`` and every cron slot
fired on the container clock. §7 requires "all scheduling is backend-
authoritative, timezone-aware and idempotent", and §22.12 requires that a
timezone change preserve correct local scheduling.

The zone is now data (``users.timezone_name``), with the old constant kept as
the fallback so an unset user behaves exactly as before. Migration v1096
backfills every existing row to ``Asia/Tashkent``, which makes the switch a
no-op on deploy rather than a silent schedule shift for live patients.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timezone
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


# Every clinic is single-region today. This is the fallback for a user whose
# `timezone_name` is NULL (created outside the migration), NOT a hardcoded
# clinical rule — see §7's "exact nonurgent times are configurable
# server-side and timezone-aware".
DEFAULT_TIMEZONE = "Asia/Tashkent"


def user_timezone_name(db: Session, user_id: Optional[int]) -> str:
    """The recipient's IANA zone name, or the clinic default."""
    if not user_id:
        return DEFAULT_TIMEZONE
    try:
        from app.models.user import User

        row = db.query(User.timezone_name).filter(User.id == user_id).first()
        if row and row[0]:
            return str(row[0])
    except Exception as exc:  # pragma: no cover - defensive, never blocks a send
        logger.warning("[time_policy] timezone lookup failed for user=%s: %s", user_id, exc)
    return DEFAULT_TIMEZONE


def resolve_zone(name: Optional[str]) -> ZoneInfo:
    """ZoneInfo for `name`, falling back to the default on an unknown zone.

    A user who stored a zone the host's tzdata does not know must not lose
    notifications over it — an unresolvable zone degrades to the clinic
    default rather than raising into the router.
    """
    try:
        return ZoneInfo(name or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning("[time_policy] unknown timezone %r, using %s", name, DEFAULT_TIMEZONE)
        return ZoneInfo(DEFAULT_TIMEZONE)


def user_zone(db: Session, user_id: Optional[int]) -> ZoneInfo:
    return resolve_zone(user_timezone_name(db, user_id))


def local_now(db: Session, user_id: Optional[int]) -> datetime:
    """Current wall-clock time in the recipient's zone."""
    return datetime.now(timezone.utc).astimezone(user_zone(db, user_id))


def in_quiet_hours(
    local_time: time,
    start: Optional[time],
    end: Optional[time],
) -> bool:
    """Whether `local_time` falls inside a quiet-hours window.

    Handles the overnight case (22:00–07:00) where the window wraps past
    midnight, which a naive ``start <= t <= end`` gets backwards — that
    comparison would treat 23:00 as OUTSIDE a 22:00–07:00 window and push a
    non-urgent reminder into the middle of the night.
    """
    if start is None or end is None:
        return False
    if start == end:
        return False
    if start < end:
        return start <= local_time < end
    return local_time >= start or local_time < end
