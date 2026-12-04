"""Minimal mobile liveness/build identity and fail-closed readiness contract."""

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient


def test_mobile_liveness_is_public_and_process_only() -> None:
    from app.bootstrap.mobile_app import create_mobile_app

    response = TestClient(create_mobile_app()).get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service_role": "mobile_api"}


def test_mobile_health_discloses_build_only_to_the_internal_probe() -> None:
    from app.bootstrap.mobile_app import create_mobile_app
    from app.core.config import settings

    client = TestClient(create_mobile_app())
    public = client.get("/health")
    internal = client.get(
        "/health",
        headers={"X-Internal-Probe": settings.CRON_SECRET},
    )

    assert public.status_code == 200
    assert public.json() == {"status": "ok", "service_role": "mobile_api"}
    assert internal.status_code == 200
    assert internal.json()["service_role"] == "mobile_api"
    assert internal.json()["commit_sha"] == settings.GIT_COMMIT_SHA

    rendered = json.dumps(internal.json()).lower()
    for secret_name in ("database_url", "secret_key", "encryption_key", "cron_secret"):
        assert secret_name not in rendered


def test_mobile_readiness_fails_closed_when_the_schema_version_table_is_missing() -> None:
    from sqlalchemy import inspect, text

    from app.bootstrap.mobile_app import create_mobile_app
    from app.core.config import settings
    from app.db.database import engine

    # A migrated PostgreSQL test database has this table; establish the
    # advertised precondition instead of relying on SQLite create_all.
    # Preserve the actual migration receipts and restore on every exit.
    with engine.begin() as connection:
        existed = inspect(connection).has_table("alembic_version")
        if existed:
            connection.execute(text(
                "ALTER TABLE alembic_version RENAME TO readiness_probe_saved_alembic_version"
            ))
    try:
        response = TestClient(create_mobile_app()).get(
            "/health/ready",
            headers={"X-Internal-Probe": settings.CRON_SECRET},
        )
    finally:
        if existed:
            with engine.begin() as connection:
                connection.execute(text(
                    "ALTER TABLE readiness_probe_saved_alembic_version RENAME TO alembic_version"
                ))

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["service_role"] == "mobile_api"
    assert body["conditions"]["schema_head"] == {
        "matches": False,
        "expected_count": 1,
        "applied_count": 0,
    }


def test_mobile_readiness_reports_not_ready_when_database_is_unavailable(monkeypatch) -> None:
    from sqlalchemy.exc import SQLAlchemyError

    from app.bootstrap import mobile_health
    from app.bootstrap.mobile_app import create_mobile_app
    from app.core.config import settings

    class UnavailableEngine:
        def connect(self):
            raise SQLAlchemyError("connection URL must never be exposed")

    monkeypatch.setattr(mobile_health, "app_engine", UnavailableEngine())
    response = TestClient(create_mobile_app()).get(
        "/health/ready",
        headers={"X-Internal-Probe": settings.CRON_SECRET},
    )

    assert response.status_code == 503
    assert response.json()["conditions"]["schema_head"] == {
        "matches": False,
        "expected_count": 0,
        "applied_count": 0,
    }
    assert "connection URL" not in json.dumps(response.json())


def test_mobile_readiness_rejects_a_pool_budget_that_exceeds_the_live_server(monkeypatch) -> None:
    from app.bootstrap import mobile_health
    from app.bootstrap.mobile_app import create_mobile_app
    from app.core.config import settings

    monkeypatch.setattr(
        mobile_health,
        "_schema_head_condition",
        lambda: {"matches": True, "expected_count": 1, "applied_count": 1},
    )
    monkeypatch.setattr(
        mobile_health,
        "_db_pool_budget_condition",
        lambda: {
            "fits": False,
            "actual_max_connections": 50,
            "processes": 100,
            "worst_case_total": 400,
            "reserved": 8,
            "process_source": "fleet_override",
        },
    )

    response = TestClient(create_mobile_app()).get(
        "/health/ready", headers={"X-Internal-Probe": settings.CRON_SECRET}
    )

    assert response.status_code == 503
    assert response.json()["conditions"]["db_pool_budget"]["fits"] is False


class _CapacityResult:
    """One `read_server_connection_capacity` row: myrehab-pg as deployed."""

    def mappings(self):
        return self

    def one(self):
        return {
            "maximum": 50,
            "super_reserved": 10,
            "role_reserved": 5,
            "runtime_superuser": False,
            "runtime_reserved_access": False,
        }

    def scalar_one(self):
        return 50


class _CapacityConnection:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def execute(self, _statement, _params=None):
        return _CapacityResult()


class _CapacityEngine:
    url = SimpleNamespace(username="myrehab_app")

    def connect(self):
        return _CapacityConnection()


def _pool_env(monkeypatch, **values: str) -> None:
    for name in (
        "DB_SERVER_RESERVED_CONNECTIONS",
        "DB_POOL_MAX_PER_PROCESS",
        "DB_RATE_LIMIT_CONNECTIONS",
        "DB_ADMIN_POOL_CONNECTIONS",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def test_mobile_pool_condition_counts_the_slots_the_server_reserves(monkeypatch) -> None:
    """Mobile readiness must see the 15 slots myrehab-pg keeps from app roles.

    It read only `SHOW max_connections`, so the deployed shape (7 processes,
    42 worst-case connections) reported 42 + 8 <= 50 as a fit while the app
    role can hold 35 (superuser_reserved_connections=10, reserved_connections=5).
    The api's probed /health already passes the server capacity (main.py:1490).
    """
    from app.bootstrap import mobile_health

    _pool_env(
        monkeypatch,
        DB_MAX_CONNECTIONS="50",
        DB_RESERVED_CONNECTIONS="8",
        DB_EXPECTED_PROCESSES="7",
        RATE_LIMIT_BACKEND="postgres",
    )
    monkeypatch.setattr(mobile_health, "app_engine", _CapacityEngine())

    condition = mobile_health._db_pool_budget_condition()

    assert condition == {
        "fits": False,
        "actual_max_connections": 50,
        "processes": 7,
        # 7 x (3 + 2 rate limit), plus the scheduler's pool (4) once (P2-T18 follow-up).
        "worst_case_total": 39,
        "scheduler_connections": 4,
        "reserved": 8,
        "effective_reserved_connections": 23,
        "process_source": "fleet_override",
    }


def test_mobile_pool_condition_fits_the_fleet_p0_configures(monkeypatch) -> None:
    """Staging slots stopped, 4 real processes, the reserve declared: it fits."""
    from app.bootstrap import mobile_health

    _pool_env(
        monkeypatch,
        DB_MAX_CONNECTIONS="50",
        DB_RESERVED_CONNECTIONS="8",
        DB_SERVER_RESERVED_CONNECTIONS="15",
        DB_EXPECTED_PROCESSES="4",
        DB_POOL_MAX_PER_PROCESS="3",
        RATE_LIMIT_BACKEND="postgres",
        DATABASE_URL="postgresql://admin@localhost/myrehab_test",
        APP_DATABASE_URL="postgresql://app@localhost/myrehab_test",
    )
    monkeypatch.setattr(mobile_health, "app_engine", _CapacityEngine())

    condition = mobile_health._db_pool_budget_condition()

    assert condition["fits"] is True
    # 4 x (2 + 2 rate limit + 1 admin), plus the scheduler's pool (4) once: the
    # reserve leaves each process 2, under its cap of 3 (P2-T18 follow-up).
    assert condition["worst_case_total"] == 24
    assert condition["scheduler_connections"] == 4
    assert condition["effective_reserved_connections"] == 23


def test_mobile_pool_condition_states_the_scheduler_share_when_the_server_is_unread(
    monkeypatch,
) -> None:
    """Its worst case includes the share, so it states the share beside it."""
    from sqlalchemy.exc import SQLAlchemyError

    from app.bootstrap import mobile_health

    class _Unreachable:
        url = SimpleNamespace(username="app")

        def connect(self):
            raise SQLAlchemyError("unreachable")

    _pool_env(monkeypatch, DB_EXPECTED_PROCESSES="4")
    monkeypatch.setattr(mobile_health, "app_engine", _Unreachable())

    condition = mobile_health._db_pool_budget_condition()

    assert condition["fits"] is False
    assert condition["scheduler_connections"] == 4


def _healthy_runtime(monkeypatch):
    from app.bootstrap import mobile_health

    monkeypatch.setattr(
        mobile_health,
        "_schema_head_condition",
        lambda: {"matches": True, "expected_count": 1, "applied_count": 1},
    )
    monkeypatch.setattr(
        mobile_health,
        "_db_pool_budget_condition",
        lambda: {
            "fits": True,
            "actual_max_connections": 50,
            "processes": 7,
            "worst_case_total": 42,
            "reserved": 8,
            "process_source": "fleet_override",
        },
    )
    return mobile_health


def _readiness(monkeypatch, limiter_condition):
    from app.bootstrap.mobile_app import create_mobile_app
    from app.core.config import settings

    mobile_health = _healthy_runtime(monkeypatch)
    # S1: production readiness is a property of the declared class, not the label.
    monkeypatch.setenv("DEPLOYMENT_CLASS", "production")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setattr(mobile_health, "rate_limiter_condition", lambda: limiter_condition)
    return TestClient(create_mobile_app()).get(
        "/health/ready", headers={"X-Internal-Probe": settings.CRON_SECRET}
    )


def test_mobile_readiness_rejects_per_process_rate_limits(monkeypatch) -> None:
    response = _readiness(
        monkeypatch,
        {
            "decorators": "memory",
            "enforcement_scope": "per_process",
            "split_brain": False,
        },
    )

    assert response.status_code == 503
    assert response.json()["conditions"]["shared_rate_limit"]["ready"] is False


def test_mobile_readiness_rejects_split_brain_rate_limits(monkeypatch) -> None:
    response = _readiness(
        monkeypatch,
        {
            "decorators": "postgres",
            "enforcement_scope": "shared",
            "split_brain": True,
            "store": {"healthy": True},
        },
    )

    assert response.status_code == 503


def test_mobile_readiness_rejects_an_unhealthy_shared_store(monkeypatch) -> None:
    response = _readiness(
        monkeypatch,
        {
            "decorators": "postgres",
            "enforcement_scope": "shared",
            "split_brain": False,
            "store": {
                "healthy": False,
                "last_error": "postgresql://secret@host/database",
            },
        },
    )

    assert response.status_code == 503
    rendered = json.dumps(response.json())
    assert "secret@host" not in rendered


def test_mobile_readiness_accepts_a_healthy_shared_store(monkeypatch) -> None:
    response = _readiness(
        monkeypatch,
        {
            "decorators": "postgres",
            "enforcement_scope": "shared",
            "split_brain": False,
            "store": {"healthy": True},
        },
    )

    assert response.status_code == 200
