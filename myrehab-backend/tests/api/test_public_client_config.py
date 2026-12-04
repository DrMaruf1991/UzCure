"""Tests for the public PWA kill-switch config endpoint.

The safety property under test is SAFE DEFAULTS: nothing here may enable a PWA
capability by accident, and no missing/malformed configuration may change the
behaviour production has today.
"""

import importlib

import pytest

MOD = "app.api.endpoints.public_client_config"

FLAG_VARS = [
    "PWA_ENABLED",
    "PWA_SERVICE_WORKER_REGISTRATION_ENABLED",
    "PWA_OFFLINE_CACHE_ENABLED",
    "PWA_INSTALL_PROMPT_ENABLED",
    "PWA_KILL_SWITCH",
    "PWA_CACHE_SCHEMA_VERSION",
    "PWA_SERVICE_WORKER_VERSION",
    "PWA_MINIMUM_CLIENT_VERSION",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Every test starts from 'nothing configured', so a leaked ambient variable
    cannot silently change an outcome."""
    for v in FLAG_VARS:
        monkeypatch.delenv(v, raising=False)


def cfg():
    mod = importlib.import_module(MOD)
    return mod.build_client_config().model_dump()


# ───────────────────────────── safe defaults ─────────────────────────────


def test_unconfigured_preserves_current_production_behaviour():
    """No env vars set — the state a fresh deploy is in — must leave every PWA
    capability ON, i.e. exactly what production does today."""
    c = cfg()
    assert c["pwa"]["enabled"] is True
    assert c["pwa"]["service_worker_registration_enabled"] is True
    assert c["pwa"]["offline_cache_enabled"] is True
    assert c["pwa"]["install_prompt_enabled"] is True
    assert c["pwa"]["emergency_kill_switch"] is False


@pytest.mark.parametrize("junk", ["", "  ", "flase", "maybe", "0.5", "null", "None"])
def test_malformed_values_fall_back_to_default_not_off(monkeypatch, junk):
    """A typo must NOT disable a clinical client's PWA, and must not enable
    anything either — it falls back to the documented default."""
    monkeypatch.setenv("PWA_SERVICE_WORKER_REGISTRATION_ENABLED", junk)
    assert cfg()["pwa"]["service_worker_registration_enabled"] is True


@pytest.mark.parametrize("junk", ["", "  ", "flase", "maybe"])
def test_malformed_kill_switch_does_not_trigger_shutdown(monkeypatch, junk):
    """The kill switch must fire only on an explicit, recognised value."""
    monkeypatch.setenv("PWA_KILL_SWITCH", junk)
    c = cfg()
    assert c["pwa"]["emergency_kill_switch"] is False
    assert c["pwa"]["enabled"] is True


# ───────────────────────────── explicit control ─────────────────────────────


@pytest.mark.parametrize("val", ["0", "false", "FALSE", "no", "off", "disabled"])
def test_explicit_false_disables(monkeypatch, val):
    monkeypatch.setenv("PWA_SERVICE_WORKER_REGISTRATION_ENABLED", val)
    assert cfg()["pwa"]["service_worker_registration_enabled"] is False


@pytest.mark.parametrize("val", ["1", "true", "TRUE", "yes", "on", "enabled"])
def test_explicit_true_enables(monkeypatch, val):
    monkeypatch.setenv("PWA_OFFLINE_CACHE_ENABLED", val)
    assert cfg()["pwa"]["offline_cache_enabled"] is True


def test_flags_are_independent(monkeypatch):
    """Disabling caching must not disable registration, and vice versa."""
    monkeypatch.setenv("PWA_OFFLINE_CACHE_ENABLED", "false")
    c = cfg()
    assert c["pwa"]["offline_cache_enabled"] is False
    assert c["pwa"]["service_worker_registration_enabled"] is True
    assert c["pwa"]["install_prompt_enabled"] is True


# ───────────────────────────── kill switch ─────────────────────────────


def test_kill_switch_overrides_every_other_flag(monkeypatch):
    """One lever an operator can pull during an incident without reasoning about
    which sub-flag matters."""
    for v in (
        "PWA_ENABLED",
        "PWA_SERVICE_WORKER_REGISTRATION_ENABLED",
        "PWA_OFFLINE_CACHE_ENABLED",
        "PWA_INSTALL_PROMPT_ENABLED",
    ):
        monkeypatch.setenv(v, "true")
    monkeypatch.setenv("PWA_KILL_SWITCH", "true")
    c = cfg()
    assert c["pwa"]["emergency_kill_switch"] is True
    for key in (
        "enabled",
        "service_worker_registration_enabled",
        "offline_cache_enabled",
        "install_prompt_enabled",
    ):
        assert c["pwa"][key] is False, f"{key} must be forced off by the kill switch"


# ───────────────────────────── schema / disclosure ─────────────────────────────


def test_cache_schema_version_defaults_and_is_overridable(monkeypatch):
    assert cfg()["pwa"]["cache_schema_version"] == "1"
    monkeypatch.setenv("PWA_CACHE_SCHEMA_VERSION", "7")
    assert cfg()["pwa"]["cache_schema_version"] == "7"


def test_contract_shape_matches_the_agreed_document():
    """Pins the exact agreed contract — a field rename is a breaking change."""
    c = cfg()
    assert c["workspace_system_admin_access_enabled"] is False
    assert set(c.keys()) == {
        "schema_version",
        "generated_at",
        "cache_ttl_seconds",
        "pwa",
        "chat_attachments",
        "workspace_system_admin_access_enabled",
    }
    assert c["schema_version"] == 1
    assert c["cache_ttl_seconds"] == 60
    assert set(c["pwa"].keys()) == {
        "enabled",
        "service_worker_registration_enabled",
        "offline_cache_enabled",
        "install_prompt_enabled",
        "emergency_kill_switch",
        "rollout_percent",
        "minimum_client_version",
        "service_worker_version",
        "cache_schema_version",
    }


def test_chat_attachment_limits_are_published(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "CHAT_ATTACHMENTS_ENABLED", True)
    c = cfg()["chat_attachments"]
    assert c == {
        "enabled": True,
        "max_bytes": {"image": 10485760, "file": 26214400, "video": 52428800},
        "allowed_extensions": ["doc", "docx", "jpeg", "jpg", "mov", "mp4", "pdf", "png", "webp"],
    }


def test_generated_at_is_iso8601_utc():
    from datetime import datetime

    ts = cfg()["generated_at"]
    assert ts.endswith("Z")
    datetime.fromisoformat(ts.replace("Z", "+00:00"))


def test_minimum_client_version_defaults_to_null(monkeypatch):
    assert cfg()["pwa"]["minimum_client_version"] is None
    monkeypatch.setenv("PWA_MINIMUM_CLIENT_VERSION", "2.0.0")
    assert cfg()["pwa"]["minimum_client_version"] == "2.0.0"


def test_payload_leaks_no_version_or_infrastructure_detail():
    """L-01: /health deliberately hides commit/version from anonymous callers.
    This endpoint is also unauthenticated and must not reintroduce that leak."""
    import json

    c = cfg()
    blob = json.dumps(c).lower()
    # NOTE: "version" now appears legitimately as a FIELD NAME in the agreed
    # contract (schema_version, service_worker_version, cache_schema_version), so
    # this asserts on sensitive markers rather than that substring.
    for forbidden in (
        "commit",
        "sha256",
        "password",
        "secret",
        "token",
        "postgres",
        "azure",
        "sk-ant",
        "sk-proj",
        "connection",
        "database",
        "hostname",
        "environment",
    ):
        assert forbidden not in blob, f"payload leaks {forbidden!r}"
    # The version fields must be opaque generation markers, NOT a build/commit.
    assert len(c["pwa"]["service_worker_version"]) <= 32
    assert len(c["pwa"]["cache_schema_version"]) <= 32


def test_payload_contains_no_unexpected_types():
    c = cfg()
    for key, val in c["pwa"].items():
        # rollout_percent is the one int in the pwa block; bool is a subclass of
        # int, so it is listed explicitly rather than relying on that.
        assert isinstance(val, (bool, int, str, type(None))), f"{key} has unexpected type"
    assert isinstance(c["pwa"]["rollout_percent"], int)
    assert not isinstance(c["pwa"]["rollout_percent"], bool)
    assert isinstance(c["schema_version"], int)
    assert isinstance(c["cache_ttl_seconds"], int)


# ─────────────────── cache visibility (shared-cache safety) ───────────────────
#
# Verified against the live endpoint on 2026-07-21: CORS returns
# `Access-Control-Allow-Origin` only for an allowed Origin, and Starlette adds
# `Vary: Origin` in that same branch. A disallowed origin — or a request with no
# Origin header — therefore comes back with NO `Vary`.
#
#   Origin: uzcure.com        -> Vary: Origin      + ACAO
#   Origin: evil.example.com  -> (no Vary)         + (no ACAO)
#   (no Origin header)        -> (no Vary)         + (no ACAO)
#
# Marked `public`, a shared cache could store the no-ACAO variant keyed by URL
# alone and serve it to a browser on uzcure.com. The fetch then fails CORS, the
# client resolves UNTRUSTED, and under the fail-safe contract it registers no
# service worker and suppresses the install prompt — silently.


@pytest.fixture(scope="module")
def http_client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


ORIGIN_CASES = [
    pytest.param({"Origin": "https://uzcure.com"}, id="allowed-origin"),
    pytest.param({"Origin": "https://evil.example.com"}, id="disallowed-origin"),
    pytest.param({}, id="no-origin-header"),
]


@pytest.mark.parametrize("headers", ORIGIN_CASES)
def test_response_is_never_marked_publicly_cacheable(http_client, headers):
    """THE regression. `public` + an origin-dependent response without `Vary` on
    every path is a shared-cache poisoning shape."""
    r = http_client.get("/api/public/client-config", headers=headers)
    assert r.status_code == 200
    cc = r.headers.get("Cache-Control", "")
    assert "public" not in cc, f"response is publicly cacheable ({cc!r})"
    assert "private" in cc


@pytest.mark.parametrize("headers", ORIGIN_CASES)
def test_cache_ttl_is_preserved_in_every_origin_case(http_client, headers):
    """Making it private must not silently drop the TTL — that would stampede the
    API on every tab and reload."""
    r = http_client.get("/api/public/client-config", headers=headers)
    assert f"max-age={60}" in r.headers.get("Cache-Control", "")


def test_endpoint_is_reachable_without_authentication(http_client):
    """It is the source of truth for a kill switch; requiring auth would make it
    useless to a signed-out client."""
    assert http_client.get("/api/public/client-config").status_code == 200


# ─────────────────────── controlled rollout (milestone 4) ───────────────────
#
# The server sets HOW MANY devices may register, never WHICH. This endpoint is
# unauthenticated and cached for 60s, so per-user targeting would break caching
# and disclose cohort membership to anyone who asks. The client buckets itself.


def test_rollout_defaults_to_nobody():
    """Shipping the field must change no behaviour. A rollout is an explicit act."""
    assert cfg()["pwa"]["rollout_percent"] == 0


@pytest.mark.parametrize("raw,expected", [("0", 0), ("1", 1), ("25", 25), ("100", 100)])
def test_rollout_accepts_valid_percentages(monkeypatch, raw, expected):
    monkeypatch.setenv("PWA_ROLLOUT_PERCENT", raw)
    assert cfg()["pwa"]["rollout_percent"] == expected


@pytest.mark.parametrize("junk", ["8O", "", "  ", "abc", "50%", "1e2", "null", "-"])
def test_malformed_rollout_fails_CLOSED_not_open(monkeypatch, junk):
    """Unlike the boolean flags, which fall back to their documented default, a
    bad percentage falls back to ZERO. '8O' (letter O) silently becoming 80% of
    devices is far worse than it becoming nobody -- and an operator notices 0%
    immediately."""
    monkeypatch.setenv("PWA_ROLLOUT_PERCENT", junk)
    assert cfg()["pwa"]["rollout_percent"] == 0


@pytest.mark.parametrize("raw,expected", [("-5", 0), ("101", 100), ("100000", 100)])
def test_out_of_range_is_clamped(monkeypatch, raw, expected):
    monkeypatch.setenv("PWA_ROLLOUT_PERCENT", raw)
    assert cfg()["pwa"]["rollout_percent"] == expected


def test_kill_switch_forces_the_rollout_to_zero(monkeypatch):
    """An emergency shutdown must not leave a live rollout percentage behind for
    the next client that reads the document."""
    monkeypatch.setenv("PWA_ROLLOUT_PERCENT", "100")
    monkeypatch.setenv("PWA_KILL_SWITCH", "true")
    c = cfg()
    assert c["pwa"]["emergency_kill_switch"] is True
    assert c["pwa"]["rollout_percent"] == 0


def test_rollout_is_independent_of_the_other_flags(monkeypatch):
    monkeypatch.setenv("PWA_ROLLOUT_PERCENT", "10")
    c = cfg()
    assert c["pwa"]["rollout_percent"] == 10
    assert c["pwa"]["service_worker_registration_enabled"] is True
    assert c["pwa"]["install_prompt_enabled"] is True

@pytest.mark.parametrize("host,enabled,expected", [("api-staging.uzcure.com", True, True), ("api-staging.uzcure.com", False, False), ("api.uzcure.com", True, False)])
def test_admin_capability_matches_the_request_host(monkeypatch, host, enabled, expected):
    from types import SimpleNamespace
    from fastapi import Response
    import importlib
    mod = importlib.import_module(MOD)
    monkeypatch.setattr(mod.settings, "WORKSPACE_ACCESS_ENABLED", True)
    monkeypatch.setattr(mod.settings, "WORKSPACE_SYSTEM_ADMIN_ACCESS_ENABLED", enabled)
    request = SimpleNamespace(url=SimpleNamespace(hostname=host))
    document = mod.get_client_config.__wrapped__(request=request, response=Response())
    assert document.workspace_system_admin_access_enabled is expected
