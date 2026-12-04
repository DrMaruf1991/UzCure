"""A doctor-confirmed demonstration's address must be fetchable by the patient.

Measured on staging 2026-09-29 (job 825c8e86, asset e5741450): confirm stored
`https://staging.uzcure.com/api/plans/jobs/.../media/.../content`. The web host
only serves static files - neither staging nor production nginx proxies `/api`
there - and auth cookies are host-only on the API host, so that address
returned the web 404 page to every direct consumer (patient Today page, patient
plan page, published plan rows). The doctor's own page only worked because it
re-routes the path through its API client. The confirmed exercise also kept
`media_state: "unavailable"` beside `has_video: true`.

The address is now built from the API host the doctor actually called, and
only when that host is HTTPS on the application's own domain.
"""

from types import SimpleNamespace

import pytest

from app.features.plan_generation.api.media_routes import public_api_origin
from app.features.plan_generation.infrastructure import media_service

SETTINGS = SimpleNamespace(APP_BASE_URL="https://staging.uzcure.com", APP_DOMAIN="uzcure.com")


def _request(host: str, proto: str | None = "https", scheme: str = "http"):
    headers = {"host": host}
    if proto is not None:
        headers["x-forwarded-proto"] = proto
    return SimpleNamespace(headers=headers, url=SimpleNamespace(scheme=scheme))


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr("app.features.plan_generation.api.media_routes.get_settings", lambda: SETTINGS)
    monkeypatch.setattr(media_service, "get_settings", lambda: SETTINGS)


@pytest.mark.parametrize(
    "host", ["api-staging.uzcure.com", "api.uzcure.com", "mobile-api-staging.uzcure.com", "API.UzCure.com"]
)
def test_the_api_host_the_doctor_called_is_the_origin(host):
    assert public_api_origin(_request(host)) == f"https://{host.lower()}"


@pytest.mark.parametrize(
    ("host", "proto"),
    [
        ("evil.example", "https"),  # not our domain
        ("uzcure.com.evil.example", "https"),  # suffix trick
        ("xuzcure.com", "https"),  # not a subdomain
        ("api-staging.uzcure.com", "http"),  # cleartext
        ("api-staging.uzcure.com:8443", "https"),  # port smuggling
        ("user@api.uzcure.com", "https"),  # userinfo
        ("", "https"),
        ("localhost:8000", None),  # local development
    ],
)
def test_any_other_host_is_refused(host, proto):
    assert public_api_origin(_request(host, proto)) is None


@pytest.mark.parametrize("app_domain", ["staging.uzcure.com", "uzcure.com", "www.uzcure.com"])
def test_the_real_deployed_domain_settings_accept_their_api_hosts(monkeypatch, app_domain):
    """Staging sets APP_DOMAIN to its WEB host (staging.uzcure.com); the API host
    api-staging.uzcure.com is its sibling, not its subdomain. Live on staging
    2026-09-29 the first version refused it and kept the web-host address."""
    settings = SimpleNamespace(APP_BASE_URL="https://" + app_domain, APP_DOMAIN=app_domain)
    monkeypatch.setattr("app.features.plan_generation.api.media_routes.get_settings", lambda: settings)
    for host in ("api-staging.uzcure.com", "api.uzcure.com"):
        assert public_api_origin(_request(host)) == f"https://{host}"
    for host in ("evil.example", "uzcure.com.evil.example", "xuzcure.com"):
        assert public_api_origin(_request(host)) is None


def test_the_confirmed_url_uses_the_api_origin():
    url = media_service.media_url("job-1", "asset-1", api_origin="https://api-staging.uzcure.com")
    assert url == "https://api-staging.uzcure.com/api/plans/jobs/job-1/media/asset-1/content"


def test_without_a_verified_origin_the_configured_base_is_kept():
    """Local development and service-level callers keep the previous form."""
    assert media_service.media_url("job-1", "asset-1") == "https://staging.uzcure.com/api/plans/jobs/job-1/media/asset-1/content"


def test_the_stored_identity_is_host_independent():
    url = media_service.media_url("job-1", "asset-1", api_origin="https://api.uzcure.com")
    assert media_service.matches_asset(url, "job-1", "asset-1")
