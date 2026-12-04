"""SQLite reproduction of E4-6 / W5-e: a superseded job refuses an edit.

The PostgreSQL regression (test_a_failed_newer_job_never_strands_the_last_good_plan.py)
is skipped without a PostgreSQL URL. The defect is not PostgreSQL-specific:
EditPlanUseCase checked only `status == succeeded`, so a plan whose episode a
newer generation had superseded still took revisions that could never be
approved (a second competing draft). Driven through GET and POST
/jobs/{id}/edit with real episode rows; a superseded episode with no newer
work still answers the question (C7-1) and stays editable.
"""

from __future__ import annotations

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields
from tests.features.plan_generation.api.current_plan_fixture import current_plan

from app.features.plan_generation.api import routes
from app.models.plan_generation_episode import PlanGenerationEpisode
from tests.features.plan_generation.api import review_route_harness as harness

PATIENT = 5


@pytest.fixture
def api(monkeypatch):
    client, factory = harness.build(monkeypatch)
    monkeypatch.setattr(routes, "assert_patient_access", lambda *args, **kwargs: None)
    with factory() as db:
        db.add_all(
            [
                PlanGenerationEpisode(id=1, patient_id=PATIENT, clinic_id=harness.CLINIC_ID,
                                      opened_by_user_id=harness.DOCTOR_ID, sequence=1, status="superseded"),
                PlanGenerationEpisode(id=2, patient_id=PATIENT, clinic_id=harness.CLINIC_ID,
                                      opened_by_user_id=harness.DOCTOR_ID, sequence=2, status="open",
                                      supersedes_episode_id=1),
            ]
        )
        db.commit()
    harness.add_job(factory, job_id="old-job", result=current_plan(), patient_id=PATIENT, episode_id=1)
    return client, factory


def _edit(client, job_id):
    job = client.get(f"/api/plans/jobs/{job_id}").json()
    edited = dict(job["result"])
    edited["phases"][0]["goal"] = "Reduce pain and swelling"
    return job, client.post(
        f"/api/plans/jobs/{job_id}/edit",
        json={**review_fields(client, job_id, editing=True), **{"edited_result": edited, "expected_edit_count": job["edit_count"]}},
    )


def test_a_plan_superseded_by_a_newer_plan_refuses_an_edit(api):
    client, factory = api
    harness.add_job(factory, job_id="new-job", result=current_plan(), patient_id=PATIENT, episode_id=2,
                    request_hash="h-new")
    job, response = _edit(client, "old-job")
    assert job["episode_status"] != "open"
    assert response.status_code == 409, response.text
    assert response.json()["reason"] == "EPISODE_NOT_CURRENT"
    assert response.json()["details"] == {"episode_status": "superseded"}
    assert client.get("/api/plans/jobs/old-job").json()["edit_count"] == 0


def test_a_plan_behind_a_failed_newer_submission_can_still_be_edited(api):
    client, factory = api
    harness.add_job(factory, job_id="failed-job", result=None, status="failed", patient_id=PATIENT,
                    episode_id=2, request_hash="h-failed")
    job, response = _edit(client, "old-job")
    assert job["episode_status"] == "open"
    assert response.status_code == 200, response.text
