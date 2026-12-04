"""The liveness probe App Service restarts on never touches the database
(review §12.4): not through its handler, not through the rate limiters."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints.health import router as health_router
from app.core.rate_middleware import BurstProtectionMiddleware, RateLimitMiddleware, _manager


def test_liveness_answers_while_the_database_is_down(monkeypatch):
    monkeypatch.setattr("app.core.rate_middleware._rate_limit_disabled_for_tests", lambda: False)

    def database_down():
        raise ConnectionError("the Postgres-backed limiter cannot reach the database")

    monkeypatch.setattr(_manager, "get_limiter", database_down)
    app = FastAPI()
    app.add_middleware(BurstProtectionMiddleware, requests_per_second=20)
    app.add_middleware(RateLimitMiddleware, requests_per_minute=100)
    app.include_router(health_router)
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
