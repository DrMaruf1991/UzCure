"""An approved job's read names the patient and the plan it wrote (HX AGENT-E E-05..E-08).

After approval a reloaded or deep-linked review screen holds only the job id;
GET /jobs/{id} returned `patient_id` but no `plan_id`, so nothing led from the
approved job to the plan the patient now has. Driven through approve then read.
"""

from __future__ import annotations

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields
from tests.features.plan_generation.api.current_plan_fixture import current_plan

from tests.features.plan_generation.api import review_route_harness as harness


@pytest.fixture
def api(monkeypatch):
    return harness.build(monkeypatch)


def test_the_read_after_approval_names_the_written_plan(api):
    client, factory = api
    harness.add_job(factory, job_id="appr-job", result=current_plan(), patient_id=None)
    before = client.get("/api/plans/jobs/appr-job").json()
    assert before["plan_id"] is None
    approved = client.post(
        "/api/plans/jobs/appr-job/approve",
        json={**review_fields(client, 'appr-job'), **{"expected_edit_count": 0, "finding_dispositions": harness.dispositions_for(before)}},
    )
    assert approved.status_code == 201, approved.text
    after = client.get("/api/plans/jobs/appr-job").json()
    assert after["status"] == "approved"
    assert after["plan_id"] == approved.json()["plan_id"] == 501


def test_a_job_that_was_never_approved_names_no_plan(api):
    client, factory = api
    harness.add_job(factory, job_id="open-job", result=current_plan())
    assert client.get("/api/plans/jobs/open-job").json()["plan_id"] is None
