"""Actual PostgreSQL preservation, independent of the destructive suite fixture."""
import importlib.util
import os
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError


def test_usage_basis_upgrade_preserves_history_and_refuses_lossy_downgrade():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires PostgreSQL (TEST_DATABASE_URL); the test works in its own schema, rolled back")
    spec = importlib.util.spec_from_file_location("usage_basis_migration", Path(__file__).resolve().parents[2] / "alembic/versions/v1193_usage_basis.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine(url)
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            assert "test" in connection.execute(text("select current_database()")).scalar_one()
            schema = "usage_basis_test_" + uuid4().hex
            connection.execute(text(f"create schema {schema}"))
            connection.execute(text(f"set local search_path to {schema}"))
            connection.execute(text("create table llm_usage_logs(id integer primary key, estimated_cost_usd numeric(10,6))"))
            connection.execute(text("insert into llm_usage_logs values(1,0.7)"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert connection.execute(text("select usage_basis from llm_usage_logs")).scalar_one() is None
                migration.downgrade()
                assert connection.execute(text("select estimated_cost_usd from llm_usage_logs")).scalar_one() == Decimal("0.700000")
                migration.upgrade()
                connection.execute(text("update llm_usage_logs set usage_basis='reserved_estimate'"))
                with pytest.raises(RuntimeError, match="history must be preserved"):
                    migration.downgrade()
            assert connection.execute(text("select usage_basis from llm_usage_logs")).scalar_one() == "reserved_estimate"
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(text("update llm_usage_logs set usage_basis='billed_actual'"))
            assert connection.execute(text("select estimated_cost_usd from llm_usage_logs")).scalar_one() == Decimal("0.700000")
        finally:
            transaction.rollback()
    engine.dispose()

