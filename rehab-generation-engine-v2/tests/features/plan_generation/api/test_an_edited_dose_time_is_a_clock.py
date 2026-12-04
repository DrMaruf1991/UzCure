"""A doctor's edited dose time is a 24-hour HH:MM clock or the edit is refused (C8-9).

The HH:MM pattern lived only in the entity's JSON schema (`json_schema_extra`),
which pydantic does not enforce, so POST /jobs/{id}/edit stored "8am" and
"25:99". At approval the schedule writer resolves a medicine's clocks
all-or-nothing, so one bad entry silently withheld the whole medicine's
reminder schedule as "requires configuration".
"""

from __future__ import annotations

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields
from tests.features.plan_generation.api.current_plan_fixture import current_plan

from tests.features.plan_generation.api import review_route_harness as harness

_MED = {
    "time": "Morning and evening",
    "medication": "Paracetamol",
    "dose": "500 mg",
    "instructions": "",
    "duration": "5 days",
    "frequency": "twice daily",
    "notes": "",
}


@pytest.fixture
def api(monkeypatch):
    client, factory = harness.build(monkeypatch)
    harness.add_job(factory, job_id="edit-job", result=current_plan(medication_schedule=[dict(_MED, dose_times=["08:00", "20:00"])]))
    return client, factory


def _edit(client, times):
    job = client.get("/api/plans/jobs/edit-job").json()
    edited = dict(job["result"])
    # A changed row must state its schedule in structured fields (ASTRA-02 run5):
    # the words "twice daily" / "5 days" are provenance, never read.
    edited["medication_schedule"] = [dict(_MED, dose_times=times, interval_days=1, course_days=5)]
    # A changed clock list is a schedule change the doctor reconciles
    # (medication_edit_contract, ASTRA-02); the clock format is checked first.
    edited["plan_metadata"] = {**edited["plan_metadata"], "medication_timing_confirmed": ["medication_schedule.0"]}
    return client.post(
        "/api/plans/jobs/edit-job/edit",
        json={**review_fields(client, 'edit-job', editing=True), **{"edited_result": edited, "expected_edit_count": job["edit_count"]}},
    )


@pytest.mark.parametrize(
    ("times", "bad_index"),
    [(["08:00", "8am"], 1), (["25:99"], 0), (["8:00", "20:00"], 0), (["08:00", "20:60"], 1)],
)
def test_a_dose_time_that_is_not_a_clock_is_refused_by_path(api, times, bad_index):
    client, factory = api
    response = _edit(client, times)
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == "JOB_NOT_APPROVABLE"
    assert body["reason"] == "DOSE_TIME_INVALID"
    assert f"medication_schedule.0.dose_times.{bad_index}" in body["details"]["paths"]
    assert client.get("/api/plans/jobs/edit-job").json()["edit_count"] == 0


def test_clock_times_are_accepted(api):
    client, factory = api
    response = _edit(client, ["07:30", "19:30"])
    assert response.status_code == 200, response.text
    stored = client.get("/api/plans/jobs/edit-job").json()["result"]["medication_schedule"][0]
    assert stored["dose_times"] == ["07:30", "19:30"]
