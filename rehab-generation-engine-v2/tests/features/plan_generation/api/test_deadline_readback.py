"""Expiry is time-dependent even when a failed row and its ETag are unchanged."""
from datetime import datetime, timedelta, timezone
from .test_retry_route import api, _failed  # noqa: F401
from app.models.plan_generation_job import PlanGenerationJob


def test_expired_failure_does_not_offer_retry(api):
    client, factory = api
    _failed(factory)
    with factory() as db:
        row = db.get(PlanGenerationJob, "failed-job")
        row.generation_deadline_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    response = client.get("/api/plans/jobs/failed-job")
    assert response.status_code == 200, response.text
    assert response.json()["generation_deadline_at"]
    assert response.json()["retryable"] is False


def test_conditional_get_changes_when_deadline_crosses(api, monkeypatch):
    from app.features.plan_generation.api import routes
    client, factory = api
    _failed(factory)
    first = client.get("/api/plans/jobs/failed-job")
    assert first.status_code == 200, first.text
    assert first.json()["retryable"] is True
    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(timezone.utc) + timedelta(hours=1)
    monkeypatch.setattr(routes, "datetime", Later)
    second = client.get("/api/plans/jobs/failed-job", headers={"If-None-Match": first.headers["etag"]})
    assert second.status_code == 200, second.text
    assert second.json()["retryable"] is False
    assert second.headers["etag"] != first.headers["etag"]
