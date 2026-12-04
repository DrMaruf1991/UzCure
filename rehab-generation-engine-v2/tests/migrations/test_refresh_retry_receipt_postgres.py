"""Exercise the actual additive migration twice, preserving sessions and grants."""

import importlib.util
import json
import os
from pathlib import Path
import uuid

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif("postgresql" not in URL, reason="Requires isolated PostgreSQL")


def test_actual_migration_roundtrip_preserves_sessions_and_nonowner_access(monkeypatch):
    parsed = make_url(URL)
    isolated_container = (
        parsed.host == "postgres-test"
        and parsed.database == "uzcure_release_test"
        and os.environ.get("ENVIRONMENT") == "test"
    )
    assert parsed.host in {"localhost", "127.0.0.1"} or isolated_container, (
        "Mutating migration probe requires localhost or the isolated verifier database"
    )
    suffix = uuid.uuid4().hex[:10]
    schema, role = f"refresh_schema_{suffix}", f"refresh_role_{suffix}"
    path = Path(__file__).resolve().parents[2] / "alembic/versions/v1114_refresh_retry_receipt.py"
    spec = importlib.util.spec_from_file_location("refresh_receipt_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine(URL)
    try:
        with engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            connection.execute(text(f"CREATE ROLE {role} NOSUPERUSER NOBYPASSRLS"))
            connection.execute(text(f"SET LOCAL search_path TO {schema}"))
            connection.execute(
                text(
                    "CREATE TABLE user_sessions (id int PRIMARY KEY, token_hash text, is_active boolean)"
                )
            )
            connection.execute(text("INSERT INTO user_sessions VALUES (1, 'existing-hash', true)"))
            connection.execute(text(f"GRANT USAGE ON SCHEMA {schema} TO {role}"))
            connection.execute(text(f"GRANT SELECT, UPDATE ON user_sessions TO {role}"))
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
            for _ in range(2):
                migration.upgrade()
                row = connection.execute(
                    text("SELECT token_hash, is_active, refresh_retry_receipt FROM user_sessions")
                ).one()
                assert tuple(row) == ("existing-hash", True, None)
                connection.execute(text(f"SET LOCAL ROLE {role}"))
                assert (
                    connection.execute(
                        text(
                            "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"
                        )
                    ).scalar()
                    is False
                )
                connection.execute(
                    text(
                        "UPDATE user_sessions SET refresh_retry_receipt = CAST(:receipt AS jsonb) WHERE id=1"
                    ),
                    {"receipt": json.dumps({"version": 1})},
                )
                assert connection.execute(
                    text("SELECT refresh_retry_receipt FROM user_sessions")
                ).scalar() == {"version": 1}
                connection.execute(text("RESET ROLE"))
                migration.downgrade()
                assert tuple(
                    connection.execute(
                        text("SELECT token_hash, is_active FROM user_sessions")
                    ).one()
                ) == ("existing-hash", True)
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
            connection.execute(text(f"DROP ROLE {role}"))
    finally:
        engine.dispose()
