"""§7 per-user timezone + quiet-hours window arithmetic (v1096).

Quiet hours were evaluated against a hardcoded Asia/Tashkent constant. The
zone is now `users.timezone_name`, and the interesting case is the overnight
window (22:00–07:00), where a naive `start <= t <= end` comparison silently
inverts and pushes a non-urgent reminder into the middle of the night.
"""

from datetime import time
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from app.services.time_policy import (
    DEFAULT_TIMEZONE,
    in_quiet_hours,
    resolve_zone,
)


class TestQuietHoursWindow:
    @pytest.mark.parametrize(
        "now,expected",
        [
            (time(23, 0), True),  # after start, before midnight
            (time(2, 0), True),  # after midnight, before end
            (time(6, 59), True),  # last minute inside
            (time(7, 0), False),  # end is exclusive
            (time(21, 59), False),  # just before start
            (time(12, 0), False),  # middle of the day
        ],
    )
    def test_overnight_window_wraps_midnight(self, now, expected):
        """22:00–07:00 is the realistic case and the one that breaks naively."""
        assert in_quiet_hours(now, time(22, 0), time(7, 0)) is expected

    @pytest.mark.parametrize(
        "now,expected",
        [
            (time(13, 0), True),
            (time(12, 0), True),
            (time(15, 0), False),
            (time(11, 59), False),
        ],
    )
    def test_same_day_window(self, now, expected):
        assert in_quiet_hours(now, time(12, 0), time(15, 0)) is expected

    def test_unset_window_is_never_quiet(self):
        assert in_quiet_hours(time(3, 0), None, None) is False
        assert in_quiet_hours(time(3, 0), time(22, 0), None) is False
        assert in_quiet_hours(time(3, 0), None, time(7, 0)) is False

    def test_zero_length_window_is_never_quiet(self):
        """start == end must mean 'no quiet hours', not 'always quiet'."""
        assert in_quiet_hours(time(3, 0), time(9, 0), time(9, 0)) is False


class TestZoneResolution:
    def test_known_zone_resolves(self):
        assert resolve_zone("Europe/Stockholm") == ZoneInfo("Europe/Stockholm")

    def test_unknown_zone_degrades_to_default(self):
        """An unresolvable zone must not cost the user their notifications."""
        assert resolve_zone("Mars/Olympus_Mons") == ZoneInfo(DEFAULT_TIMEZONE)

    def test_none_resolves_to_default(self):
        assert resolve_zone(None) == ZoneInfo(DEFAULT_TIMEZONE)

    def test_default_is_the_zone_the_router_used_to_hardcode(self):
        """Backfill parity: the fallback must equal the removed constant, or
        the v1096 deploy would silently shift every existing user's window."""
        assert DEFAULT_TIMEZONE == "Asia/Tashkent"


class TestUserTimezoneLookup:
    def test_missing_user_id_falls_back(self):
        from app.services.time_policy import user_timezone_name

        assert user_timezone_name(MagicMock(), None) == DEFAULT_TIMEZONE

    def test_db_failure_falls_back_rather_than_raising(self):
        """A timezone lookup must never break a send."""
        from app.services.time_policy import user_timezone_name

        db = MagicMock()
        db.query.side_effect = RuntimeError("db down")
        assert user_timezone_name(db, 1) == DEFAULT_TIMEZONE
