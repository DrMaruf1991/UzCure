import os

import pytest


pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"),
    reason="mobile schema readiness requires PostgreSQL TEST_DATABASE_URL",
)


def test_mobile_readiness_requires_the_exact_database_head() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.bootstrap.mobile_app import create_mobile_app
    from app.core.config import settings
    from app.db.database import app_engine

    script = ScriptDirectory.from_config(Config("alembic.ini"))
    heads = tuple(script.get_heads())
    assert len(heads) == 1
    parent = script.get_revision(heads[0]).down_revision
    assert isinstance(parent, str)

    with app_engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(255) PRIMARY KEY)"
            )
        )
        original = tuple(
            connection.execute(text("SELECT version_num FROM alembic_version")).scalars()
        )

    client = TestClient(create_mobile_app())
    headers = {"X-Internal-Probe": settings.CRON_SECRET}
    try:
        with app_engine.begin() as connection:
            connection.execute(text("DELETE FROM alembic_version"))
            connection.execute(
                text("INSERT INTO alembic_version (version_num) VALUES (:revision)"),
                {"revision": heads[0]},
            )

        ready = client.get("/health/ready", headers=headers)
        assert ready.status_code == 200
        assert ready.json()["conditions"]["schema_head"] == {
            "matches": True,
            "expected_count": 1,
            "applied_count": 1,
        }

        with app_engine.begin() as connection:
            connection.execute(text("DELETE FROM alembic_version"))
            connection.execute(
                text("INSERT INTO alembic_version (version_num) VALUES (:revision)"),
                {"revision": parent},
            )

        stale = client.get("/health/ready", headers=headers)
        assert stale.status_code == 503
        assert stale.json()["conditions"]["schema_head"]["matches"] is False
        assert client.get("/health/live").status_code == 200
    finally:
        with app_engine.begin() as connection:
            connection.execute(text("DELETE FROM alembic_version"))
            for revision in original:
                connection.execute(
                    text("INSERT INTO alembic_version (version_num) VALUES (:revision)"),
                    {"revision": revision},
                )
