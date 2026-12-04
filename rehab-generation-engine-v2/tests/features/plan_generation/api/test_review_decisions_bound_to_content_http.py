"""P4 through the real review routes: a decision on old content does not approve new content.

The doctor's screen meets this as HTTP: GET the job, POST /edit, POST /approve.
A finding disposition and an acute activation permission made before an edit
that changed their content are refused at /approve with their machine reason
(409 JOB_NOT_APPROVABLE), the doctor's read shows the server's invalidation
record, and a decision made on the content now in the plan approves.
"""

from __future__ import annotations

from copy import deepcopy

import pytest

from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.api.current_plan_fixture import current_plan, refresh_presentations, review_fields

DOSE_FINDING = {
    "finding_id": "c4dose000001",
    "code": "EXERCISE_DOSE_AWAITING_DOCTOR",
    "claim_path": "phases.0.exercises.0",
    "message_key": "finding.EXERCISE_DOSE_AWAITING_DOCTOR",
    "detail": "the dose was not stated",
}


@pytest.fixture
def api(monkeypatch):
    return harness.build(monkeypatch)


def _edit(client, job_id, change):
    job = client.get(f"/api/plans/jobs/{job_id}").json()
    edited = deepcopy(job["result"])
    change(edited)
    response = client.post(
        f"/api/plans/jobs/{job_id}/edit",
        json={"edited_result": edited, "expected_edit_count": job["edit_count"], **review_fields(client, job_id, editing=True)},
    )
    assert response.status_code == 200, response.text
    return client.get(f"/api/plans/jobs/{job_id}").json()


def _approve(client, job_id, dispositions):
    job = client.get(f"/api/plans/jobs/{job_id}").json()
    return client.post(
        f"/api/plans/jobs/{job_id}/approve",
        json={"expected_edit_count": job["edit_count"], "finding_dispositions": dispositions, **review_fields(client, job_id)},
    )


def _reps(value):
    def change(edited):
        edited["phases"][0]["exercises"][0]["reps"] = value

    return change


def test_a_disposition_on_changed_content_is_refused_and_a_new_one_approves(api):
    client, factory = api
    harness.add_job(factory, job_id="dose", result=current_plan(findings=[dict(DOSE_FINDING)]))
    decided_on = harness.dispositions_for(client.get("/api/plans/jobs/dose").json())

    job = _edit(client, "dose", _reps(99))
    [finding] = job["result"]["findings"]
    assert finding["finding_id"] != DOSE_FINDING["finding_id"]
    [entry] = [r for r in job["result"]["__meta"]["review_invalidations"] if r["kind"] == "finding_disposition"]
    assert entry["previous_finding_id"] == DOSE_FINDING["finding_id"]

    refused = _approve(client, "dose", decided_on)
    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert (body["code"], body["reason"]) == ("JOB_NOT_APPROVABLE", "FINDING_DISPOSITION_INVALIDATED")
    assert body["details"] == {"finding_ids": [finding["finding_id"]]}
    assert harness.RecordingPlanWriter.written == []

    approved = _approve(client, "dose", harness.dispositions_for(job))
    assert approved.status_code == 201, approved.text
    assert harness.RecordingPlanWriter.written[-1]["phases"][0]["exercises"][0]["reps"] == 99


def test_an_activation_permission_does_not_survive_a_plan_edit(api):
    client, factory = api
    plan = current_plan()
    plan["__meta"]["artifact"] = {"safety_review": {"state": "ACUTE_ACTIVATION_REVIEW", "concerns": []}}
    harness.add_job(factory, job_id="acute", result=plan)

    def permit(edited):
        edited["plan_metadata"]["acute_review_decision"] = {
            "decision": "ACTIVATION_PERMITTED",
            "note": "Seen in clinic today.",
        }

    job = _edit(client, "acute", permit)
    assert job["result"]["__meta"]["acute_review"]["decision"] == "ACTIVATION_PERMITTED"
    job = _edit(client, "acute", _reps(99))
    assert "acute_review" not in job["result"]["__meta"]
    [entry] = [r for r in job["result"]["__meta"]["review_invalidations"] if r["kind"] == "acute_review"]
    assert entry["previous"]["note"] == "Seen in clinic today."

    refused = _approve(client, "acute", harness.dispositions_for(job))
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "ACUTE_REVIEW_UNDECIDED"

    job = _edit(client, "acute", permit)
    refresh_presentations(factory, "acute")  # the web app refreshes the languages before approving
    approved = _approve(client, "acute", harness.dispositions_for(client.get("/api/plans/jobs/acute").json()))
    assert approved.status_code == 201, approved.text


def test_invalidated_decisions_are_undecided_items_of_the_new_revision_in_the_decision_queue(api):
    """The review screen and Approve agree (approval_readiness): every retired
    decision is an undecided, blocking queue item carrying the new revision."""
    client, factory = api
    plan = current_plan(findings=[dict(DOSE_FINDING)])
    plan["__meta"]["artifact"] = {"safety_review": {"state": "ACUTE_ACTIVATION_REVIEW", "concerns": []}}
    harness.add_job(factory, job_id="queue", result=plan)

    def permit(edited):
        edited["plan_metadata"]["acute_review_decision"] = {
            "decision": "ACTIVATION_PERMITTED",
            "note": "Seen in clinic today.",
        }

    job = _edit(client, "queue", permit)
    # A save that changes nothing the finding is about (the screen echoes the
    # read's dose projection back) keeps the finding and its id.
    assert [row["finding_id"] for row in job["result"]["findings"]] == [DOSE_FINDING["finding_id"]]
    assert not job["result"]["__meta"].get("review_invalidations")
    acute = next(i for i in job["review"]["decision_queue"] if i["kind"] == "acute_review")
    assert acute["current_decision"]["decision"] == "ACTIVATION_PERMITTED" and not acute["blocks_approval"]

    job = _edit(client, "queue", _reps(99))
    revision = job["edit_count"]
    queue = {item["kind"]: item for item in job["review"]["decision_queue"]}
    acute = queue["acute_review"]
    assert acute["current_decision"] is None and acute["blocks_approval"] is True
    assert acute["blocking_reason"] == "ACUTE_REVIEW_UNDECIDED" and acute["revision"] == revision
    assert [(e["revision"], e["confirmed_revision"]) for e in acute["details"]["invalidated"]] == [(revision, revision - 1)]
    # The dose finding is editable content: a read-only note (plan-review/1.2.0, UI-R9).
    assert "finding_group" not in queue
    group = next(item for item in job["review"]["notes"] if item["kind"] == "finding_group")
    [new_id] = [row["finding_id"] for row in job["result"]["findings"]]
    assert group["finding_ids"] == [new_id] and group["current_decision"] is None and group["revision"] == revision
    assert group["details"]["invalidated"][0]["previous_finding_id"] == DOSE_FINDING["finding_id"]
    blockers = [b["reason"] for b in job["review"]["readiness"]["blockers"]]
    assert "ACUTE_REVIEW_UNDECIDED" in blockers and job["review"]["readiness"]["approvable"] is False
