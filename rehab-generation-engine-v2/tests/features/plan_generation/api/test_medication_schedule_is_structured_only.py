"""One operative medicine schedule: the canonically typed structured fields (ASTRA-02 run5, ASTRA-R5-01).

ASTRA-02 (run5, web dbd916a1 / engine 771f040): a doctor could change a row's
`frequency`/`duration`/`time` wording, tick the confirmation, and save; the
readback held wording that contradicted the structured schedule the engine
executes. The tick recorded an assertion, not agreement. The wording is now the
generated/quoted provenance only: an edit can never rewrite it, the display is
rendered from the structured fields, and a changed row whose schedule cannot be
read from its structured fields alone stays unresolved and is refused.

ASTRA-R5-01: the edit route accepted "2", "true", "14", ["1","3"]; the schedule
reader (prescription_time.structured_timing) treats those as unstated or false.
A changed row's timing values must have the exact types the reader accepts.
"""

from __future__ import annotations

import pytest

from app.services.prescription_time import structured_cadence, structured_timing
from tests.features.plan_generation.api.test_medication_timing_edit_is_reconciled import (  # noqa: F401
    _LEGACY_TIME_ONLY,
    _ONCE_DAILY_7,
    _edit,
    _stored,
    api,
)

_CONFIRM = ["medication_schedule.0"]


@pytest.mark.parametrize(
    "change",
    [
        {"duration": "14 days"},
        {"frequency": "every other day"},
        {"frequency": "as needed"},
        {"frequency": "twice daily"},
        {"time": "10:00"},
    ],
)
def test_confirmed_wording_that_contradicts_the_structured_schedule_is_refused(api, change):
    response = _edit(api, [dict(_ONCE_DAILY_7, **change), dict(_LEGACY_TIME_ONLY)], confirmed=_CONFIRM)
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["reason"] == "MEDICATION_TIMING_CONTRADICTORY"
    assert body["details"] == {"paths": [f"medication_schedule.0.{next(iter(change))}"]}
    assert _stored(api)["edit_count"] == 0


def test_a_structured_change_keeps_the_original_wording_as_provenance(api):
    response = _edit(api, [dict(_ONCE_DAILY_7, course_days=14), dict(_LEGACY_TIME_ONLY)], confirmed=_CONFIRM)
    assert response.status_code == 200, response.text
    job = _stored(api)
    row = job["result"]["medication_schedule"][0]
    assert (row["duration"], row["course_days"]) == ("7 days", 14)
    record = job["result"]["__meta"]["medication_timing_confirmations"][-1] if "__meta" in job["result"] else None
    if record is not None:
        assert record["wording"] == "provenance"


def test_a_new_medicine_may_not_invent_operative_wording(api):
    added = dict(_ONCE_DAILY_7, medication="SYNTHETIC-NEW", frequency="three times a week")
    response = _edit(api, [dict(_ONCE_DAILY_7), dict(_LEGACY_TIME_ONLY), added], confirmed=["medication_schedule.2"])
    assert response.status_code == 409, response.text
    assert "medication_schedule.2.frequency" in response.json()["details"]["paths"]
    blank = dict(_ONCE_DAILY_7, medication="SYNTHETIC-NEW", time="", frequency="", duration="")
    assert _edit(api, [dict(_ONCE_DAILY_7), dict(_LEGACY_TIME_ONLY), blank], confirmed=["medication_schedule.2"]).status_code == 200


def test_a_changed_row_whose_schedule_cannot_be_derived_stays_unresolved(api):
    unknown = dict(_ONCE_DAILY_7, course_days=None, interval_days=None, doses_per_day=None, dose_times=[])
    response = _edit(api, [unknown, dict(_LEGACY_TIME_ONLY)], confirmed=_CONFIRM)
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["reason"] == "MEDICATION_TIMING_UNCONFIRMED"
    assert set(body["details"]["paths"]) >= {"medication_schedule.0.interval_days", "medication_schedule.0.course_days"}


@pytest.mark.parametrize(
    "change",
    [
        {"doses_per_day": "1"},
        {"doses_per_day": True},
        {"doses_per_day": 1.0},
        {"as_needed": "false"},
        {"open_course": "false"},
        {"interval_days": "1"},
        {"course_days": "14"},
        {"course_days": 14.0},
        {"weekdays": ["1", "3"], "interval_days": None},
        {"weekdays": [True], "interval_days": None},
        {"weekdays": [1, 1], "interval_days": None},
        {"weekdays": [8], "interval_days": None},
        {"dose_times": ["08:00", "08:00"], "doses_per_day": None},
        {"course_days": 0},
    ],
)
def test_a_non_canonical_timing_type_is_refused_at_the_edit_boundary(api, change):
    response = _edit(api, [dict(_ONCE_DAILY_7, **change), dict(_LEGACY_TIME_ONLY)], confirmed=_CONFIRM)
    assert response.status_code == 409, response.text
    body = response.json()
    if body["reason"] != "EDIT_SCHEMA_INVALID":  # the plan schema may refuse a range first
        assert body["reason"] == "MEDICATION_TIMING_CONTRADICTORY"
        assert f"medication_schedule.0.{next(iter(change))}" in body["details"]["paths"]
    assert _stored(api)["edit_count"] == 0


def test_canonical_values_are_stored_exactly_and_read_by_the_scheduler(api):
    row = dict(_ONCE_DAILY_7, interval_days=None, weekdays=[1, 3], course_days=14, as_needed=False, open_course=None)
    response = _edit(api, [row, dict(_LEGACY_TIME_ONLY)], confirmed=_CONFIRM)
    assert response.status_code == 200, response.text
    stored = _stored(api)["result"]["medication_schedule"][0]
    assert (stored["weekdays"], stored["course_days"], stored["interval_days"]) == ([1, 3], 14, None)
    timing = structured_timing(stored)
    assert timing.course_days == 14 and structured_cadence(timing) is not None
