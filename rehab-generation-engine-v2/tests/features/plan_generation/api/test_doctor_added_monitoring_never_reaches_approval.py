"""A doctor-added monitoring row never reaches the plan writer at approval (HX CB§13, monitoring 500).

CB§13: a doctor who added a home-monitoring row in the editor (with
`evidence_pmids: []`) got HTTP 500 at approve: the plan writer compiled the
row into monitoring rules (plan_writer.py:747). The section was retired on
2026-10-01 (domain/retired_plan_fields.py); an edit and an approval now
strip it, so the approval succeeds and the written plan carries none.
Driven through POST /jobs/{id}/edit then /approve.
"""

from __future__ import annotations

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields
from tests.features.plan_generation.api.current_plan_fixture import current_plan

from tests.features.plan_generation.api import review_route_harness as harness

MONITORING = [
    {
        "parameter": "Knee swelling",
        "frequency": "daily",
        "min_value": None,
        "max_value": None,
        "action": "Call the clinic",
        "evidence_pmids": [],
    }
]


@pytest.fixture
def api(monkeypatch):
    client, factory = harness.build(monkeypatch)
    harness.add_job(factory, job_id="mon-job", result=current_plan())
    return client, factory


def _approve(client, job_id):
    job = client.get(f"/api/plans/jobs/{job_id}").json()
    return client.post(
        f"/api/plans/jobs/{job_id}/approve",
        json={**review_fields(client, job_id), **{"expected_edit_count": job["edit_count"], "finding_dispositions": harness.dispositions_for(job)}},
    )


def test_an_edit_with_monitoring_then_approval_succeeds_without_it(api):
    client, _ = api
    job = client.get("/api/plans/jobs/mon-job").json()
    edited = dict(job["result"], monitoring_parameters=MONITORING)
    saved = client.post(
        "/api/plans/jobs/mon-job/edit",
        json={**review_fields(client, 'mon-job', editing=True), **{"edited_result": edited, "expected_edit_count": job["edit_count"]}},
    )
    assert saved.status_code == 200, saved.text
    assert "monitoring_parameters" not in client.get("/api/plans/jobs/mon-job").json()["result"]
    approved = _approve(client, "mon-job")
    assert approved.status_code == 201, approved.text
    assert "monitoring_parameters" not in harness.RecordingPlanWriter.written[-1]


def test_a_stored_result_that_still_carries_monitoring_is_approved_without_it(api):
    """A result stored before the retirement, or written by any other path."""
    client, factory = api
    harness.add_job(factory, job_id="old-mon-job", result=current_plan(monitoring_parameters=MONITORING),
                    request_hash="h-old-mon")
    approved = _approve(client, "old-mon-job")
    assert approved.status_code == 201, approved.text
    assert "monitoring_parameters" not in harness.RecordingPlanWriter.written[-1]
