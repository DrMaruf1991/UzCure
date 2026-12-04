"""/health must not answer 503 because its own diagnostic query failed.

The endpoint reads `SELECT version_num FROM alembic_version` to report schema
drift, inside a try/except commented "a DB without alembic is reported, not
fatal". On PostgreSQL that comment was wrong: a failed statement aborts the
WHOLE transaction, so catching the Python exception left the connection
poisoned and the NEXT statement on it -- read_server_connection_capacity --
died with InFailedSqlTransaction. That second error reached the outer handler
and /health answered 503 database:"error" for a perfectly healthy database.

This is not a test-only concern. myrehab-deploy rolls containers one at a time
and RESTORES THE PREVIOUS RELEASE on a failed health check, so any cause that
makes this one diagnostic query fail -- no alembic_version table, a permission
change, a mid-migration window -- would roll back a good deploy.

The guard is the FAILURE MODE, not the table: the query is forced to fail and
the endpoint must still report the database as healthy.
"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import text

import app.core.config as config
from app.db.database import engine
from app.main import app

pytestmark = pytest.mark.skipif(
    engine.dialect.name != "postgresql",
    reason="SQLite does not abort the transaction on a failed statement",
)


@pytest.mark.asyncio
async def test_health_is_healthy_when_the_alembic_probe_fails(monkeypatch):
    secret = "alembic-probe-failure-secret"
    monkeypatch.setattr(config.settings, "CRON_SECRET", secret)

    # Hide the real table while preserving its exact schema, indexes and rows.
    # Committed DDL is needed because the HTTP handler uses another connection;
    # always restore it, including when the request or assertion fails.
    with engine.begin() as conn:
        existed = conn.execute(text("SELECT to_regclass('public.alembic_version')")).scalar() is not None
        if existed:
            conn.execute(text("ALTER TABLE alembic_version RENAME TO health_probe_saved_alembic_version"))
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/health", headers={"X-Internal-Probe": secret})
    finally:
        if existed:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE health_probe_saved_alembic_version RENAME TO alembic_version"))

    body = response.json()
    assert response.status_code == 200, body
    assert body["database"] == "ok", body
    # db_pool is only reached AFTER the probe, so its presence is the proof
    # that the transaction survived rather than being abandoned mid-block.
    assert "db_pool" in body, body
    assert isinstance(body["db_pool"]["scheduler_connections"], int), body["db_pool"]
