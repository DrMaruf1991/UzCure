"""PHI and time rules of the admin audit reader (journey: test_admin_audit_events_reader.py)."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.core.db_time import as_utc, to_naive_in, zone_named
from app.services.admin_audit_reader import redact_detail

TASHKENT = ZoneInfo("Asia/Tashkent")


@pytest.mark.parametrize(
    "detail, expected",
    [
        ("clinic_id=3", {"clinic_id": "3"}),
        (
            "clinic_id=3 approved=True reason=Patient Karimova declined",
            {"clinic_id": "3", "approved": "True"},
        ),
        ("full_access role=doctor clinic_id=None", {"role": "doctor", "clinic_id": "None"}),
        ("set cumulative top-up to 12.00 USD", {}),
        ("doctor verification approved", {}),
        ("reason=clinic_id=9", {}),
        ("patient_name=Ali clinic_id=4", {"clinic_id": "4"}),
        (None, {}),
        ("", {}),
    ],
)
def test_only_allowlisted_identifier_tokens_leave_the_server(detail, expected):
    assert redact_detail(detail) == expected


def test_a_naive_value_is_read_in_the_session_zone():
    stored = datetime(2026, 9, 17, 14, 51, 5)  # written at 09:51:05Z on an Asia/Tashkent session
    assert as_utc(stored, TASHKENT) == datetime(2026, 9, 17, 9, 51, 5, tzinfo=timezone.utc)
    assert as_utc(stored, timezone.utc) == stored.replace(tzinfo=timezone.utc)
    aware = datetime(2026, 9, 17, 9, 0, tzinfo=timezone(timedelta(hours=2)))
    assert as_utc(aware, TASHKENT) == datetime(2026, 9, 17, 7, 0, tzinfo=timezone.utc)
    assert as_utc(None, TASHKENT) is None


def test_a_bound_is_compared_in_the_session_zone():
    instant = datetime(2026, 9, 17, 9, 51, tzinfo=timezone.utc)
    assert to_naive_in(instant, TASHKENT) == datetime(2026, 9, 17, 14, 51)
    assert to_naive_in(datetime(2026, 9, 17, 9, 51), TASHKENT) == datetime(2026, 9, 17, 14, 51)


@pytest.mark.parametrize("name", ["UTC", "Etc/UTC", "GMT", "", None])
def test_utc_names(name):
    assert zone_named(name) == timezone.utc


def test_named_zone_and_unsupported_zone():
    assert zone_named("Asia/Tashkent") == TASHKENT
    with pytest.raises(ValueError):
        zone_named("<+05>-05")
