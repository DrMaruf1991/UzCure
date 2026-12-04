"""Rejecting a job that is still running stops the generation, as cancel does (C7-6).

RejectPlanUseCase accepts `running` (job_repo.mark_rejected guards
succeeded|running), and the route only flipped the row: the in-process
generation task kept its paid provider call running to completion; only its
terminal write was fenced out. Driven through POST /jobs/{id}/reject with the
worker's real in-process task registry.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.jobs import worker
from tests.features.plan_generation.api import review_route_harness as harness


class _RunningGeneration:
    """What the dispatcher registers per job: an asyncio task (its two methods)."""

    def __init__(self) -> None:
        self.cancelled = False

    def done(self) -> bool:
        return self.cancelled

    def cancel(self) -> bool:
        self.cancelled = True
        return True


@pytest.fixture
def api(monkeypatch):
    return harness.build(monkeypatch)


def test_rejecting_a_running_job_cancels_its_generation(api, monkeypatch):
    client, factory = api
    harness.add_job(factory, job_id="run-job", result=None, status="running", progress_step="author_grounded_rehabilitation_plan")
    task = _RunningGeneration()
    monkeypatch.setitem(worker._TASK_BY_JOB, "run-job", task)
    response = client.post("/api/plans/jobs/run-job/reject", json={"reason": "wrong patient"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "rejected"
    assert task.cancelled, "the paid generation kept running after the doctor rejected it"
    assert worker._CANCEL_REASON.pop("run-job", None) == "cancelled_by_request"


def test_a_refused_reject_stops_nothing(api, monkeypatch):
    client, factory = api
    harness.add_job(factory, job_id="queued-job", result=None, status="queued", progress_step="queued")
    task = _RunningGeneration()
    monkeypatch.setitem(worker._TASK_BY_JOB, "queued-job", task)
    response = client.post("/api/plans/jobs/queued-job/reject", json={"reason": "x"})
    assert response.status_code == 409, response.text
    assert not task.cancelled
