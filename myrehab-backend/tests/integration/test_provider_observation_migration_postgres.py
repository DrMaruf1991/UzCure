"""Actual BYTEA migration/old-row compatibility in a disposable PostgreSQL schema."""

import importlib.util
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.core.encryption import EncryptedJSON
from app.db.database import engine

pytestmark = pytest.mark.skipif(
    "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
    reason="Requires isolated PostgreSQL",
)


def test_nullable_observation_upgrade_ciphertext_and_downgrade():
    from tests.conftest import assert_safe_destructive_target

    assert_safe_destructive_target(engine)
    path = Path(__file__).resolve().parents[2] / "alembic/versions/v1138_provider_observation.py"
    spec = importlib.util.spec_from_file_location("pg_observation_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            conn.execute(sa.text("CREATE SCHEMA observation_migration_test"))
            conn.execute(sa.text("SET LOCAL search_path TO observation_migration_test"))
            conn.execute(
                sa.text(
                    "CREATE TABLE plan_generation_calls (id INTEGER PRIMARY KEY, response_json BYTEA)"
                )
            )
            conn.execute(
                sa.text("INSERT INTO plan_generation_calls VALUES (1, decode('616263', 'hex'))")
            )
            migration.op = Operations(MigrationContext.configure(conn))
            migration.upgrade()
            assert (
                conn.execute(
                    sa.text("SELECT provider_observation_json FROM plan_generation_calls")
                ).scalar_one()
                is None
            )
            value = {"version": "provider-observation/1", "provider_request_id": "req_synthetic"}
            update = sa.text(
                "UPDATE plan_generation_calls SET provider_observation_json=:value"
            ).bindparams(sa.bindparam("value", type_=EncryptedJSON()))
            conn.execute(update, {"value": value})
            raw = conn.execute(
                sa.text("SELECT provider_observation_json FROM plan_generation_calls")
            ).scalar_one()
            assert b"req_synthetic" not in bytes(raw)
            decoded = conn.execute(
                sa.text("SELECT provider_observation_json FROM plan_generation_calls").columns(
                    provider_observation_json=EncryptedJSON()
                )
            ).scalar_one()
            assert decoded == value
            migration.downgrade()
            assert (
                bytes(conn.execute(
                    sa.text("SELECT response_json FROM plan_generation_calls")
                ).scalar_one())
                == b"abc"
            )
            assert {
                c["name"]
                for c in sa.inspect(conn).get_columns(
                    "plan_generation_calls", schema="observation_migration_test"
                )
            } == {"id", "response_json"}
        finally:
            transaction.rollback()
