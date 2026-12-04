import pytest

# F-07: every PostgreSQL test reads ONE variable, TEST_DATABASE_URL (the gate exports it).
# This module builds its own table, so it runs in the conftest's per-module scratch database
# on that server (pg_scratch_database), never in the shared migrated test database.
pytestmark = [pytest.mark.integration]


def test_two_independent_apps_enforce_one_combined_login_limit(pg_scratch_database) -> None:
    DSN = pg_scratch_database
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient
    from limits import RateLimitItemPerMinute
    from limits.strategies import FixedWindowRateLimiter
    from sqlalchemy import create_engine, text

    from app.core.rate_limit_pg import PostgresRateLimitStorage

    engine = create_engine(DSN)
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS rate_limit_counters ("
                "key TEXT PRIMARY KEY, count BIGINT NOT NULL DEFAULT 0, "
                "expires_at TIMESTAMPTZ NOT NULL)"
            )
        )

    stores = [PostgresRateLimitStorage(DSN), PostgresRateLimitStorage(DSN)]
    limiters = [FixedWindowRateLimiter(store) for store in stores]
    item = RateLimitItemPerMinute(5)

    def make_app(limiter: FixedWindowRateLimiter) -> FastAPI:
        app = FastAPI()

        @app.post("/api/auth/login")
        def login_attempt(request: Request):
            allowed = limiter.hit(item, "shared-login", request.client.host)
            return {"allowed": allowed}

        return app

    clients = [TestClient(make_app(limiter)) for limiter in limiters]
    try:
        stores[0].reset()
        results = [
            clients[index % 2].post("/api/auth/login").json()["allowed"] for index in range(6)
        ]
        assert results == [True, True, True, True, True, False]
    finally:
        stores[0].reset()
        for store in stores:
            if store._engine is not None:
                store._engine.dispose()
        engine.dispose()
