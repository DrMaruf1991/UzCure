"""The patient's age sent to Call 1 is counted on the clinic's calendar day.

LEDGER E2-8: patient_repo._compute_age used date.today(), the container's UTC
date, which app/core/clinic_time.py forbids for a clinic-facing day: between
00:00 and 05:00 Tashkent on the birthday the age was one year low.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from app.core import clinic_time
from app.features.plan_generation.infrastructure import patient_repo


def test_on_the_birthday_after_midnight_in_tashkent_the_new_age_is_used(monkeypatch):
    # 2026-10-04 20:30 UTC is 2026-10-05 01:30 in Tashkent.
    instant = datetime(2026, 10, 4, 20, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(clinic_time, "clinic_today", lambda: instant.astimezone(clinic_time.CLINIC_TZ).date())

    class UTCDate(date):
        @classmethod
        def today(cls):
            return date(2026, 10, 4)

    monkeypatch.setattr(patient_repo, "date", UTCDate)
    assert patient_repo._compute_age(date(1960, 10, 5)) == 66
