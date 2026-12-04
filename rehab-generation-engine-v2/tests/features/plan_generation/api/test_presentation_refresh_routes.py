"""Refresh is an explicit scoped operation, never a generation retry."""
import sys
from types import SimpleNamespace

from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.test_presentation_authority import versioned


def test_refresh_admission_and_poll_contract(monkeypatch):
    result = versioned("ru")
    revision = result["__meta"]["artifact"]["clinical_master"]["revision"]
    operation = dict(operation_id="refresh-1", job_id="refresh-job", master_revision=revision,
        status="queued", created_at="2026-10-07T00:00:00Z", deadline_at="2026-10-07T00:04:00Z",
        completed_at=None, calls_recorded=0, max_calls=2, cost_usd=None, cost_is_partial=True,
        error_code=None, retryable=False)
    calls = []
    def enqueue(db, **kwargs):
        calls.append(kwargs)
        return operation
    def read(db, **kwargs):
        assert kwargs["clinic_id"] == 11 and kwargs["doctor_id"] == 7
        return operation
    monkeypatch.setitem(sys.modules, "app.features.plan_generation.infrastructure.presentation_refresh",
        SimpleNamespace(enqueue_presentation_refresh=enqueue, read_presentation_refresh=read))
    client, factory = harness.build(monkeypatch)
    harness.add_job(factory, job_id="refresh-job", result=result)
    response = client.post("/api/plans/jobs/refresh-job/presentations/refresh",
        json={"expected_master_revision": revision}, headers={"Idempotency-Key": "refresh-test-key-1"})
    assert response.status_code == 202, response.text
    assert response.json() == operation
    assert calls[0]["expected_master_revision"] == revision
    assert calls[0]["clinic_id"] == 11 and calls[0]["doctor_id"] == 7
    polled = client.get(f"/api/plans/jobs/refresh-job/presentations/refresh?master_revision={revision}")
    assert polled.status_code == 200, polled.text
    assert polled.json() == operation
    assert len(calls) == 1  # polling never admits another paid operation

def test_refresh_poll_missing_operation_is_read_only_null(monkeypatch):
    monkeypatch.setitem(sys.modules, "app.features.plan_generation.infrastructure.presentation_refresh",
        SimpleNamespace(read_presentation_refresh=lambda db, **kwargs: None))
    client, factory = harness.build(monkeypatch)
    result = versioned("ru")
    revision = result["__meta"]["artifact"]["clinical_master"]["revision"]
    harness.add_job(factory, job_id="refresh-job", result=result)
    response = client.get(f"/api/plans/jobs/refresh-job/presentations/refresh?master_revision={revision}")
    assert response.status_code == 200 and response.json() is None


def test_refresh_service_conflict_is_typed_409_without_raw_prose(monkeypatch):
    from app.features.plan_generation.domain.errors import DomainError
    def refuse(db, **kwargs):
        raise DomainError("internal diagnostic must not leak", code="PRESENTATION_REFRESH_NOT_ALLOWED")
    monkeypatch.setitem(sys.modules, "app.features.plan_generation.infrastructure.presentation_refresh",
        SimpleNamespace(enqueue_presentation_refresh=refuse))
    client, factory = harness.build(monkeypatch)
    result = versioned("ru")
    revision = result["__meta"]["artifact"]["clinical_master"]["revision"]
    harness.add_job(factory, job_id="refresh-job", result=result)
    response = client.post("/api/plans/jobs/refresh-job/presentations/refresh", json={"expected_master_revision":revision}, headers={"Idempotency-Key":"refresh-test-key-1"})
    assert response.status_code == 409, response.text
    assert response.json() == {"code":"PRESENTATION_REFRESH_NOT_ALLOWED", "message":"PRESENTATION_REFRESH_NOT_ALLOWED"}



def test_a_chunked_refresh_that_spent_its_calls_still_polls(monkeypatch):
    """The refresh translates in chunks: up to MAX_PRESENTATION_CALLS paid calls
    (translate x locale x chunk + verify x chunk). The status contract allowed
    two, so the poll of any refresh past two calls failed its own response
    model and the doctor's panel read the operation as unreadable."""
    from app.features.plan_generation.application.dispatch_budget import MAX_PRESENTATION_CALLS

    result = versioned("ru")
    revision = result["__meta"]["artifact"]["clinical_master"]["revision"]
    operation = dict(operation_id="refresh-1", job_id="refresh-job", master_revision=revision,
        status="succeeded", created_at="2026-10-07T00:00:00Z", deadline_at="2026-10-07T00:04:00Z",
        completed_at="2026-10-07T00:01:30Z", calls_recorded=MAX_PRESENTATION_CALLS,
        max_calls=MAX_PRESENTATION_CALLS, cost_usd=0.53, cost_is_partial=False,
        error_code=None, retryable=False)
    monkeypatch.setitem(sys.modules, "app.features.plan_generation.infrastructure.presentation_refresh",
        SimpleNamespace(read_presentation_refresh=lambda db, **kwargs: operation))
    client, factory = harness.build(monkeypatch)
    harness.add_job(factory, job_id="refresh-job", result=result)
    polled = client.get(f"/api/plans/jobs/refresh-job/presentations/refresh?master_revision={revision}")
    assert polled.status_code == 200, polled.text
    assert polled.json()["calls_recorded"] == MAX_PRESENTATION_CALLS
