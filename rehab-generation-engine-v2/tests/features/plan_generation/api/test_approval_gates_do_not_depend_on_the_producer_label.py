"""Every approval gate runs for every result, not only for one labelled three-layer (OP-4, OM-93).

ApprovePlanUseCase ran the required-content, timeline, draft, disclosure,
source-preparation, self-check and acute-review gates inside
`if is_candidate_result(job.result)`, i.e. only when `__meta.safety.pipeline`
said "three-layer". Each gate is keyed on its own record, so the label decided
nothing the gate did not already know, and a result without it (an older or
other producer's row) was approved with a blank phase goal, a declared
self-check failure or an undecided acute review. Both approval routes reach the
same use case (/approve and /approve-activate), so one gate set serves both.
"""

from __future__ import annotations

import copy

import pytest

from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations


@pytest.fixture
def api(monkeypatch):
    return harness.build(monkeypatch)


def _unlabelled(**changes) -> dict:
    body = harness.plan()
    body["__meta"] = {}
    for path, value in changes.items():
        target = body
        keys = path.split(".")
        for key in keys[:-1]:
            target = target[int(key)] if isinstance(target, list) else target.setdefault(key, {})
        target[keys[-1]] = value
    return body


CASES = {
    # (result, the reason it is refused with, its details) - v2-api-contract gap 2.
    "blank phase goal": (_unlabelled(**{"phases.0.goal": ""}), "REQUIRED_SECTION_BLANK", {"paths": ["phases.0.goal"]}),
    "blank diagnosis": (
        _unlabelled(**{"plan_metadata.diagnosis_short": " "}),
        "REQUIRED_SECTION_BLANK",
        {"paths": ["plan_metadata.diagnosis_short"]},
    ),
    # REWRITTEN 2026-10-11 (roots G-A/G-B, owner rule: minimum safety layer):
    # a failed self-check and an unconfirmed timeline are engine process
    # states and no longer refuse approval (they refused 4 of 4 staging plans);
    # the label-independence of the finding gate is driven by a HOLD-graded
    # finding instead.
    "finding graded HOLD": (
        _unlabelled(findings=[{"finding_id": "f-hold-1", "code": "REQUIRED_FACT_MISSING", "outcome": "HOLD",
                               "message_key": "finding.REQUIRED_FACT_MISSING", "detail": ""}]),
        "FINDING_DISPOSITION_MISSING",
        {"finding_ids": ["f-hold-1"]},
    ),
    "acute review undecided": (
        _unlabelled(**{"__meta.artifact": {"safety_review": {"state": "ACUTE_ACTIVATION_REVIEW", "concerns": []}}}),
        "ACUTE_REVIEW_UNDECIDED",
        {},
    ),
}


def _approve(client, job_id, undecided=()):
    job = client.get(f"/api/plans/jobs/{job_id}").json()
    decided = [row for row in harness.dispositions_for(job) if row["finding_id"] not in undecided]
    return client.post(
        f"/api/plans/jobs/{job_id}/approve",
        json={"expected_edit_count": job["edit_count"], "expected_master_revision": job["result"]["__meta"]["presentation"]["master_revision"], "finding_dispositions": decided},
    )


@pytest.mark.parametrize("name", sorted(CASES))
def test_an_unlabelled_result_meets_the_same_gate(api, name):
    client, factory = api
    result, reason, details = CASES[name]
    harness.add_job(factory, job_id="gate-job", result=current_presentations(copy.deepcopy(result)))
    response = _approve(client, "gate-job", undecided=details.get("finding_ids", []))
    assert response.status_code == 409, f"{name}: approved past the gate: {response.text}"
    assert response.json()["code"] == "JOB_NOT_APPROVABLE"
    body = response.json()
    assert (body["reason"], body["message"], body["details"]) == (reason, reason, details)
    assert harness.RecordingPlanWriter.written == []


def test_an_unlabelled_result_with_nothing_pending_still_approves(api):
    client, factory = api
    body = _unlabelled()
    body["safety_alerts"] = []  # an incumbent result's empty list means none
    harness.add_job(factory, job_id="plain-job", result=current_presentations(body))
    response = _approve(client, "plain-job")
    assert response.status_code == 201, response.text


def test_a_labelled_result_still_needs_its_doctor_completable_section(api):
    client, factory = api
    harness.add_job(factory, job_id="cand-job", result=current_presentations(harness.plan(safety_alerts=[])))
    response = _approve(client, "cand-job")
    assert response.status_code == 409
    assert response.json()["reason"] == "REQUIRED_SECTION_BLANK"
    assert "safety_alerts" in response.json()["details"]["paths"]
