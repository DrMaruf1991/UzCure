"""Patient-chart timestamps retain their instant across database drivers."""

from datetime import datetime, timedelta, timezone

from app.services.patient_chart_service import _as_utc


def test_as_utc_treats_sqlite_naive_value_as_utc() -> None:
    value = datetime(2026, 8, 17, 10, 30)

    normalized = _as_utc(value)

    assert normalized == datetime(2026, 8, 17, 10, 30, tzinfo=timezone.utc)
    assert normalized is not None and normalized.tzinfo is timezone.utc


def test_as_utc_converts_aware_value_without_changing_instant() -> None:
    tashkent = timezone(timedelta(hours=5))
    value = datetime(2026, 8, 17, 15, 30, tzinfo=tashkent)

    normalized = _as_utc(value)

    assert normalized == datetime(2026, 8, 17, 10, 30, tzinfo=timezone.utc)
