"""Protected generation diagnostics never confuse serving with clinical success."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.endpoints import health
from app.features.plan_generation.infrastructure import generation_readiness


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(health, "_probe_authorized", lambda value: value == "test-probe")
    monkeypatch.setattr(
        health, "_generation_observations", lambda: (True, True, True), raising=False
    )
    monkeypatch.setattr(generation_readiness, "_policy_conditions", lambda: (True, True))
    monkeypatch.setattr(generation_readiness, "_provider_configured", lambda: True)
    app = FastAPI()
    app.include_router(health.router)
    return TestClient(app)


def test_generation_readiness_requires_internal_authority(client):
    response = client.get("/health/generation")
    assert response.status_code == 403
    assert "checks" not in response.json()


def test_live_stays_healthy_while_generation_policy_blocks(client, monkeypatch):
    monkeypatch.setattr(generation_readiness, "_policy_conditions", lambda: (False, False))
    assert client.get("/health/live").status_code == 200
    response = client.get("/health/generation", headers={"X-Internal-Probe": "test-probe"})
    assert response.status_code == 503
    assert response.json()["checks"]["clinical_policy"] is False
    assert response.json()["end_to_end_generation_verified"] is False


def test_unknown_queue_does_not_claim_configuration_ready(client, monkeypatch):
    monkeypatch.setattr(health, "_generation_observations", lambda: (True, True, None))
    response = client.get("/health/generation", headers={"X-Internal-Probe": "test-probe"})
    assert response.status_code == 503
    assert response.json()["status"] == "UNKNOWN"


def test_configured_generation_is_still_not_a_live_clinical_certificate(client):
    response = client.get("/health/generation", headers={"X-Internal-Probe": "test-probe"})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "CONFIGURATION_READY"
    assert body["end_to_end_generation_verified"] is False
    assert "four_language_equivalence" in body["unverified"]


@pytest.mark.parametrize("done,expected", [(False, True), (True, False)])
def test_observation_uses_actual_dispatcher_task_and_runtime_queue(monkeypatch, done, expected):
    from types import SimpleNamespace
    from app.db import database
    from app.features.plan_generation.jobs import worker

    queries = []

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, query):
            queries.append(str(query))
            return SimpleNamespace(first=lambda: None)

    monkeypatch.setattr(health, "_check_db", lambda: None)
    monkeypatch.setattr(worker, "_DISPATCHER_TASK", SimpleNamespace(done=lambda: done))
    monkeypatch.setattr(database, "SessionLocal", Session)
    assert health._generation_observations() == (True, expected, True)
    assert queries == ["SELECT 1 FROM plan_generation_jobs LIMIT 1"]


def test_queue_permission_failure_is_not_ready_or_raw_error(monkeypatch):
    from app.db import database
    from app.features.plan_generation.jobs import worker

    def unavailable():
        raise RuntimeError("SECRET runtime database diagnostic")

    monkeypatch.setattr(health, "_check_db", lambda: None)
    monkeypatch.setattr(worker, "_DISPATCHER_TASK", None)
    monkeypatch.setattr(database, "SessionLocal", unavailable)
    assert health._generation_observations() == (True, False, False)
