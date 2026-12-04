"""A medicine's edited schedule is the structured fields, reconciled by the doctor (ASTRA-02, ASTRA-R4-01).

Independent audit ASTRA-02 (2026-10-09, web 31700c3f, engine b90074c): changing a
medicine's `duration` to "14 days", or its `frequency` to "every other day", "as
needed" or "twice daily", saved a row whose structured course_days, interval_days,
as_needed and doses_per_day still said 7 / 1 / false / 1. POST /edit accepted it;
the writer projects the structured fields, never the label.

ASTRA-R4-01: a legacy row with a `time` clock and no `dose_times` turned into
`dose_times: []` on an unrelated save, which switches off the writer's fallback
to the `time` clock. Absent and empty are different schedules.

The edit route now refuses a changed schedule the doctor has not confirmed
(MEDICATION_TIMING_UNCONFIRMED, by row path) and a changed schedule whose
structured fields contradict each other in the engine's own reading
(MEDICATION_TIMING_CONTRADICTORY, by field path). No label is ever read to
decide either: unknown stays unknown.
"""

from __future__ import annotations

import pytest

from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.api.current_plan_fixture import current_plan, review_fields

_ONCE_DAILY_7 = {
    "time": "Morning",
    "medication": "SYNTHETIC-A",
    "dose": "documented",
    "instructions": "",
    "frequency": "once daily",
    "duration": "7 days",
    "notes": "",
    "dose_times": ["08:00"],
    "doses_per_day": 1,
    "interval_days": 1,
    "weekdays": [],
    "as_needed": False,
    "course_days": 7,
    "open_course": False,
}
_LEGACY_TIME_ONLY = {
    "time": "08:00",
    "medication": "SYNTHETIC-LEGACY",
    "dose": "documented",
    "instructions": "",
    "frequency": "",
    "duration": "",
    "notes": "",
}


@pytest.fixture
def api(monkeypatch):
    client, factory = harness.build(monkeypatch)
    harness.add_job(
        factory,
        job_id="med-job",
        result=current_plan(medication_schedule=[dict(_ONCE_DAILY_7), dict(_LEGACY_TIME_ONLY)]),
    )
    return client


def _edit(client, rows, confirmed=None):
    job = client.get("/api/plans/jobs/med-job").json()
    edited = dict(job["result"])
    edited["medication_schedule"] = rows
    if confirmed is not None:
        edited["plan_metadata"] = {**edited["plan_metadata"], "medication_timing_confirmed": confirmed}
    return client.post(
        "/api/plans/jobs/med-job/edit",
        json={**review_fields(client, "med-job", editing=True), "edited_result": edited, "expected_edit_count": job["edit_count"]},
    )


def _stored(client):
    return client.get("/api/plans/jobs/med-job").json()


# The four ASTRA-02 reproductions: a label changed, the structured fields left as they were.
# Since ASTRA-02 run5 the wording is provenance and never editable (confirmed or
# not): refused by field (test_medication_schedule_is_structured_only).
@pytest.mark.parametrize(
    "change",
    [
        {"duration": "14 days"},
        {"frequency": "every other day"},
        {"frequency": "as needed"},
        {"frequency": "twice daily"},
    ],
)
def test_a_changed_label_with_stale_structured_fields_is_refused(api, change):
    response = _edit(api, [dict(_ONCE_DAILY_7, **change), dict(_LEGACY_TIME_ONLY)])
    assert response.status_code == 409, response.text
    body = response.json()
    assert (body["code"], body["reason"], body["message"]) == (
        "JOB_NOT_APPROVABLE",
        "MEDICATION_TIMING_CONTRADICTORY",
        "MEDICATION_TIMING_CONTRADICTORY",
    )
    assert body["details"] == {"paths": [f"medication_schedule.0.{next(iter(change))}"]}
    assert _stored(api)["edit_count"] == 0


def test_an_unconfirmed_structured_change_is_refused_until_confirmed(api):
    response = _edit(api, [dict(_ONCE_DAILY_7, course_days=14), dict(_LEGACY_TIME_ONLY)])
    assert response.status_code == 409, response.text
    assert response.json()["reason"] == "MEDICATION_TIMING_UNCONFIRMED"
    assert response.json()["details"] == {"paths": ["medication_schedule.0"]}


def test_a_reconciled_change_is_saved_with_the_doctors_structured_values(api):
    reconciled = dict(_ONCE_DAILY_7, course_days=14)
    response = _edit(api, [reconciled, dict(_LEGACY_TIME_ONLY)], confirmed=["medication_schedule.0"])
    assert response.status_code == 200, response.text
    job = _stored(api)
    row = job["result"]["medication_schedule"][0]
    # The original wording is kept as provenance; the structured value is operative.
    assert (row["duration"], row["course_days"]) == ("7 days", 14)
    # The flag is consumed, not stored as plan content; the record names the row.
    assert "medication_timing_confirmed" not in job["result"]["plan_metadata"]


def test_unknown_structured_values_stay_unresolved_when_confirmed(api):
    # ASTRA-02 run5: unknown is never invented, and a confirmation no longer
    # makes an unreadable schedule "consistent"; the row stays unresolved.
    unknown = dict(_ONCE_DAILY_7, course_days=None, interval_days=None, doses_per_day=None, dose_times=[])
    response = _edit(api, [unknown, dict(_LEGACY_TIME_ONLY)], confirmed=["medication_schedule.0"])
    assert response.status_code == 409, response.text
    assert response.json()["reason"] == "MEDICATION_TIMING_UNCONFIRMED"
    assert _stored(api)["edit_count"] == 0


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"doses_per_day": 2}, "dose_times"),
        ({"as_needed": True}, "interval_days"),
        ({"weekdays": [1, 3, 5]}, "interval_days"),
        ({"open_course": True}, "course_days"),
        ({"as_needed": True, "interval_days": None, "weekdays": [2]}, "weekdays"),
    ],
)
def test_a_changed_schedule_the_engine_cannot_read_is_refused_by_field_even_when_confirmed(api, change, field):
    response = _edit(api, [dict(_ONCE_DAILY_7, **change), dict(_LEGACY_TIME_ONLY)], confirmed=["medication_schedule.0"])
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["reason"] == "MEDICATION_TIMING_CONTRADICTORY"
    assert f"medication_schedule.0.{field}" in body["details"]["paths"]


def test_an_unrelated_edit_to_a_legacy_time_only_row_needs_no_schedule_decision(api):
    # ASTRA-R4-01: only `notes` changes; `dose_times` stays absent.
    response = _edit(api, [dict(_ONCE_DAILY_7), dict(_LEGACY_TIME_ONLY, notes="Synthetic unrelated note")])
    assert response.status_code == 200, response.text
    row = _stored(api)["result"]["medication_schedule"][1]
    assert row["notes"] == "Synthetic unrelated note"
    assert "dose_times" not in row


def test_making_an_absent_clock_list_empty_is_a_schedule_change(api):
    # Absent reads the `time` clock; [] schedules no clock. Never silently.
    response = _edit(api, [dict(_ONCE_DAILY_7), dict(_LEGACY_TIME_ONLY, dose_times=[])])
    assert response.status_code == 409, response.text
    assert all(path.startswith("medication_schedule.1") for path in response.json()["details"]["paths"])


def test_deleting_or_reordering_rows_changes_no_schedule(api):
    assert _edit(api, [dict(_LEGACY_TIME_ONLY), dict(_ONCE_DAILY_7)]).status_code == 200
    assert _edit(api, [dict(_ONCE_DAILY_7)]).status_code == 200


def test_a_new_medicine_is_a_schedule_the_doctor_confirms(api):
    added = dict(_ONCE_DAILY_7, medication="SYNTHETIC-NEW")
    refused = _edit(api, [dict(_ONCE_DAILY_7), dict(_LEGACY_TIME_ONLY), added])
    assert refused.status_code == 409 and refused.json()["details"] == {"paths": ["medication_schedule.2"]}
    assert _edit(api, [dict(_ONCE_DAILY_7), dict(_LEGACY_TIME_ONLY), added], confirmed=["medication_schedule.2"]).status_code == 200


def test_a_confirmation_for_another_row_does_not_cover_the_changed_one(api):
    response = _edit(api, [dict(_ONCE_DAILY_7, course_days=14), dict(_LEGACY_TIME_ONLY)], confirmed=["medication_schedule.1"])
    assert response.status_code == 409, response.text
    assert response.json()["details"] == {"paths": ["medication_schedule.0"]}
