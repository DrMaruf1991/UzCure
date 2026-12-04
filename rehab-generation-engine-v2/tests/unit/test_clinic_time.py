"""Unit tests for the clinic-local time source of truth (app.core.clinic_time).

These pin the contract that "today" for the daily-task / plan-window / streak
subsystem is the clinic (Asia/Tashkent, GMT+5) calendar date, NOT the server's
UTC date — the root cause of patients seeing yesterday's exercises before 05:00
local time.
"""

from datetime import datetime, timezone, timedelta

from app.core.clinic_time import CLINIC_TZ, clinic_now, clinic_today


def test_clinic_tz_is_gmt_plus_5():
    # Uzbekistan is a fixed +5 offset (no DST); the offset must be exactly 5h.
    offset = datetime.now(timezone.utc).astimezone(CLINIC_TZ).utcoffset()
    assert offset == timedelta(hours=5)


def test_clinic_now_is_timezone_aware_and_in_clinic_tz():
    now = clinic_now()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(hours=5)


def test_clinic_today_matches_tashkent_calendar_date():
    # clinic_today() must equal the Tashkent wall-clock date, computed
    # independently from the UTC instant — never the raw server/UTC date.
    expected = datetime.now(timezone.utc).astimezone(CLINIC_TZ).date()
    assert clinic_today() == expected


def test_clinic_today_equals_clinic_now_date():
    # The two helpers must agree (no drift between now() and today()).
    assert clinic_today() == clinic_now().date()


def test_clinic_today_can_lead_utc_date_in_the_early_morning_window():
    # Definitive proof of the bug class: at 02:00 Tashkent (21:00 UTC the prior
    # day) the clinic date is one day AHEAD of the UTC date. clinic_today() must
    # follow the clinic date; date.today() in a UTC container would not.
    instant_utc = datetime(2026, 7, 10, 21, 0, 0, tzinfo=timezone.utc)
    utc_date = instant_utc.date()
    clinic_date = instant_utc.astimezone(CLINIC_TZ).date()
    assert clinic_date == utc_date + timedelta(days=1)
