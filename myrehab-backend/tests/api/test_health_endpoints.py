import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints.health import router as health_router
import app.core.config as config

TEST_PROBE_SECRET = "test-internal-probe-secret"


@pytest.fixture(autouse=True)
def force_probe_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRON_SECRET", TEST_PROBE_SECRET)
    monkeypatch.setattr(config.settings, "CRON_SECRET", TEST_PROBE_SECRET)
    # Unit endpoint tests isolate infrastructure; actual operator-authority
    # presence/mismatch and restricted-role access are PostgreSQL regressions.
    from app.features.plan_generation.infrastructure import admission
    monkeypatch.setattr(admission, "authoritative_capacity_configuration",
                        lambda connection: admission.capacity_configuration())


# Detailed health endpoints are gated on the internal-probe secret (SEC-005);
# these tests exercise the DETAIL responses, so they present the secret. Read
# at request time (not import time) so it always matches what the endpoint
# checks against -- conftest sets CRON_SECRET before these tests run.
@pytest.fixture
def probe():
    return {"X-Internal-Probe": TEST_PROBE_SECRET}


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(health_router)
    return TestClient(app)


def test_health_live_returns_ok(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health_ready_returns_ok_when_all_dependencies_ready(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, probe: dict
) -> None:
    monkeypatch.setattr(
        "app.api.endpoints.health._check_db",
        lambda: {"latency_ms": 3, "pool": {"pool_size": 20}},
    )
    monkeypatch.setattr(
        "app.api.endpoints.health._check_redis",
        lambda: {"mode": "redis", "ping": "ok", "latency_ms": 2},
    )
    monkeypatch.setattr(
        "app.api.endpoints.health._check_exercise_cache",
        lambda: {"loaded": True, "count": 120},
    )

    response = client.get("/health/ready", headers=probe)

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["details"]["database"] == "ok"
    assert payload["details"]["redis"] == "ok"
    assert payload["details"]["exercise_cache"] == "ok"


def test_health_ready_ok_when_redis_unavailable_redis_is_non_blocking(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, probe: dict
) -> None:
    # Contract: Redis backs only rate limiting / the circuit breaker, which
    # degrade to in-memory mode when Redis is down. /health/ready must REPORT
    # Redis but NOT gate on it (matches /health, the runtime restart probe).
    # Hard gates are DB + exercise cache. So Redis unavailable + DB/cache ok
    # => 200 ready (this is the staging case that previously blocked deploys).
    monkeypatch.setattr(
        "app.api.endpoints.health._check_db",
        lambda: {"latency_ms": 3, "pool": {"pool_size": 20}},
    )
    monkeypatch.setattr(
        "app.api.endpoints.health._check_redis",
        lambda: {"mode": "memory", "ping": "unavailable"},
    )
    monkeypatch.setattr(
        "app.api.endpoints.health._check_exercise_cache",
        lambda: {"loaded": True, "count": 120},
    )

    response = client.get("/health/ready", headers=probe)

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["details"]["redis"] == "unavailable"  # reported, not fatal


def test_health_ready_reports_not_configured_distinctly_and_stays_ready(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, probe: dict
) -> None:
    """P2-T11 fix round 1 (ruling 3): an unconfigured Redis must SAY so, not
    read as the same "unavailable" a genuine outage produces -- and must
    still not gate readiness."""
    monkeypatch.setattr(
        "app.api.endpoints.health._check_db",
        lambda: {"latency_ms": 3, "pool": {"pool_size": 20}},
    )
    monkeypatch.setattr(
        "app.api.endpoints.health._check_redis",
        lambda: {"mode": "not_configured", "ping": "not_configured"},
    )
    monkeypatch.setattr(
        "app.api.endpoints.health._check_exercise_cache",
        lambda: {"loaded": True, "count": 120},
    )

    response = client.get("/health/ready", headers=probe)

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["details"]["redis"] == "not_configured"


def test_health_ready_503_when_database_down(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, probe: dict
) -> None:
    def _db_down() -> dict:
        raise RuntimeError("db unreachable")

    monkeypatch.setattr("app.api.endpoints.health._check_db", _db_down)
    monkeypatch.setattr(
        "app.api.endpoints.health._check_redis",
        lambda: {"mode": "redis", "ping": "ok"},
    )
    monkeypatch.setattr(
        "app.api.endpoints.health._check_exercise_cache",
        lambda: {"loaded": True, "count": 120},
    )

    response = client.get("/health/ready", headers=probe)

    assert response.status_code == 503
    assert response.json()["details"]["database"] == "error"


def test_health_ready_503_when_exercise_cache_empty(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, probe: dict
) -> None:
    monkeypatch.setattr(
        "app.api.endpoints.health._check_db",
        lambda: {"latency_ms": 3, "pool": {"pool_size": 20}},
    )
    monkeypatch.setattr(
        "app.api.endpoints.health._check_redis",
        lambda: {"mode": "redis", "ping": "ok"},
    )
    monkeypatch.setattr(
        "app.api.endpoints.health._check_exercise_cache",
        lambda: {"loaded": False, "count": 0},
    )

    response = client.get("/health/ready", headers=probe)

    assert response.status_code == 503
    assert response.json()["details"]["exercise_cache"] == "empty"


def test_health_db_includes_pool_stats(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, probe: dict
) -> None:
    monkeypatch.setattr(
        "app.api.endpoints.health._check_db",
        lambda: {
            "latency_ms": 4,
            "pool": {
                "pool_size": 20,
                "checked_in": 19,
                "checked_out": 1,
                "overflow": 0,
                "max_overflow": 10,
            },
        },
    )

    response = client.get("/health/db", headers=probe)

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["details"]["connection"] == "ok"
    assert payload["details"]["pool"]["pool_size"] == 20


def test_health_redis_degraded_when_ping_not_ok(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, probe: dict
) -> None:
    monkeypatch.setattr(
        "app.api.endpoints.health._check_redis",
        lambda: {"mode": "memory", "ping": "unavailable"},
    )

    response = client.get("/health/redis", headers=probe)

    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["details"]["mode"] == "memory"


def test_check_redis_says_not_configured_and_never_dials(monkeypatch: pytest.MonkeyPatch) -> None:
    """P2-T11 fix round 1 (ruling 3): with no REDIS_URL, `_check_redis()`
    itself must say so and never even ask the rate limiter's mode or a
    client -- unlike the pre-fix "unavailable", which read identically to a
    genuine outage."""
    from app.api.endpoints import health as health_module
    from app.services import circuit_breaker

    monkeypatch.delenv("REDIS_URL", raising=False)
    dialled: list[bool] = []
    monkeypatch.setattr(
        circuit_breaker, "get_redis_client_for_cb", lambda: dialled.append(True) or None
    )

    result = health_module._check_redis()

    assert result == {"mode": "not_configured", "ping": "not_configured"}
    assert dialled == [], "must never even try to build a client when Redis is not configured"


def test_check_redis_still_reads_unavailable_on_a_real_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A CONFIGURED Redis that fails to connect must be unchanged by the
    not_configured fix: it keeps reading 'unavailable', not 'not_configured'."""
    from app.api.endpoints import health as health_module
    from app.core import rate_middleware

    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setattr(rate_middleware, "get_rate_limiter_mode", lambda: "memory")
    monkeypatch.setattr("app.services.circuit_breaker.get_redis_client_for_cb", lambda: None)

    result = health_module._check_redis()

    assert result == {"mode": "memory", "ping": "unavailable"}


def test_health_llm_returns_degraded_when_any_provider_closed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, probe: dict
) -> None:
    monkeypatch.setattr(
        "app.api.endpoints.health._check_llm_providers",
        lambda: {
            "claude": {"state": "open"},
            "gpt4o": {"state": "closed"},
            "gemini": {"state": "open"},
        },
    )

    response = client.get("/health/llm", headers=probe)

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["details"]["providers"]["gpt4o"]["state"] == "closed"


def test_health_llm_aggregates_the_nested_live_provider_shape(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, probe: dict
) -> None:
    """All closed circuits must not become an error at the group boundary."""
    providers = {
        "router": {
            "claude": {"state": "closed"},
            "openai": {"state": "closed"},
        },
        "plan_generation": {
            "openai": {"state": "closed"},
            "deepseek": {"state": "closed"},
        },
    }
    monkeypatch.setattr(
        "app.api.endpoints.health._check_llm_providers",
        lambda: providers,
    )

    response = client.get("/health/llm", headers=probe)

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["details"]["providers"] == providers


def test_readiness_requires_configured_generation_capacity(client, monkeypatch, probe):
    from app.features.plan_generation.infrastructure import admission
    monkeypatch.setattr("app.api.endpoints.health._check_db", lambda: {"latency_ms": 1})
    monkeypatch.setattr("app.api.endpoints.health._check_redis", lambda: {"ping": "ok"})
    monkeypatch.setattr("app.api.endpoints.health._check_exercise_cache", lambda: {"loaded": True, "count": 1})
    monkeypatch.setattr(admission, "capacity_configuration", lambda: {
        "configured": False, "global_limit": None, "clinic_limit": None,
        "retry_after_seconds": None})
    response = client.get("/health/ready", headers=probe)
    assert response.status_code == 503
    assert response.json()["details"]["generation_admission"]["code"] == "GENERATION_CAPACITY_NOT_CONFIGURED"
    anonymous = client.get("/health/ready")
    assert anonymous.status_code == 503
    assert "details" not in anonymous.json()
