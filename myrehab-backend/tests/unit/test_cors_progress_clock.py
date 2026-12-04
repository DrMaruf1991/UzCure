"""Cross-origin browsers must be allowed to read the server clock header."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.mark.parametrize("surface", ["web", "mobile"])
def test_server_date_is_exposed_without_widening_allowed_origins(surface, monkeypatch):
    origin = "http://localhost:3000"
    monkeypatch.setenv("CORS_ORIGINS", origin)
    if surface == "web":
        from app.main import app
    else:
        from app.bootstrap.mobile_app import _add_mobile_middleware
        app = FastAPI()
        _add_mobile_middleware(app)
    client = TestClient(app)
    response = client.get("/cors-clock-contract-probe", headers={"Origin": origin})
    assert response.headers.get("access-control-allow-origin") == origin
    exposed = {value.strip().lower() for value in response.headers.get("access-control-expose-headers", "").split(",")}
    assert {"date", "x-request-id"} <= exposed
    denied = client.get("/cors-clock-contract-probe", headers={"Origin": "https://untrusted.example"})
    assert "access-control-allow-origin" not in denied.headers


def test_the_browser_may_read_retry_after_and_the_etag(monkeypatch):
    origin = "http://localhost:3000"
    monkeypatch.setenv("CORS_ORIGINS", origin)
    from app.main import app

    response = TestClient(app).get("/cors-clock-contract-probe", headers={"Origin": origin})
    exposed = {v.strip().lower() for v in response.headers.get("access-control-expose-headers", "").split(",")}
    assert {"retry-after", "etag"} <= exposed


def test_the_web_preflight_is_cached_for_two_hours(monkeypatch):
    origin = "http://localhost:3000"
    monkeypatch.setenv("CORS_ORIGINS", origin)
    from app.main import app

    preflight = TestClient(app).options(
        "/api/plans/jobs/any",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    assert preflight.headers.get("access-control-max-age") == "7200"
