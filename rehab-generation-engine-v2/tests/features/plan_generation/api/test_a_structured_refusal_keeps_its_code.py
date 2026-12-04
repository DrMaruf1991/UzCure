"""A route's structured HTTPException keeps its own code and message (HX L-38).

Routes raise HTTPException(detail={"code": ..., "message": ...}). Mapped by
status alone (app/core/exception_handler.py), it reached the web client as
error.code "CONFLICT" / "VALIDATION_ERROR" with the dict printed by str() as
the message, so the screen showed the generic sentence and a Python repr.
Driven through POST /jobs/{id}/approve: the same Idempotency-Key reused for a
different decision is refused by its own code, IDEMPOTENCY_KEY_REUSED.
"""

from __future__ import annotations

import pytest

from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.api.current_plan_fixture import current_plan, review_fields


@pytest.fixture
def api(monkeypatch):
    client, factory = harness.build(monkeypatch)
    harness.add_job(factory, job_id="key-job", result=current_plan())
    return client


def test_a_reused_key_for_another_decision_is_refused_by_its_own_code(api):
    job = api.get("/api/plans/jobs/key-job").json()
    body = {"expected_edit_count": 0, "finding_dispositions": harness.dispositions_for(job),
            **review_fields(api, "key-job")}
    first = api.post("/api/plans/jobs/key-job/approve", json=body, headers={"Idempotency-Key": "k-1"})
    assert first.status_code == 201, first.text
    replay = api.post("/api/plans/jobs/key-job/approve", json=body, headers={"Idempotency-Key": "k-1"})
    assert replay.status_code == 201 and replay.json()["plan_id"] == first.json()["plan_id"]

    other = api.post(
        "/api/plans/jobs/key-job/approve",
        json={**body, "note": "a different decision"},
        headers={"Idempotency-Key": "k-1"},
    )
    assert other.status_code == 409, other.text
    error = other.json()["error"]
    assert error["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert error["message"].startswith("This Idempotency-Key was already used")
    assert "{" not in error["message"] and "'code'" not in error["message"]
