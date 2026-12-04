"""Prove status lookups retain a real PostgreSQL index after migration."""
import importlib.util
import os
from pathlib import Path
from uuid import uuid4
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text


def migration():
    spec = importlib.util.spec_from_file_location("status_index", Path(__file__).resolve().parents[2] / "alembic/versions/v1194_job_status_index.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def seed(connection):
    connection.execute(text("CREATE TABLE plan_generation_jobs(id integer primary key, status varchar(32), generation_deadline_at timestamp)"))
    connection.execute(text("CREATE INDEX ix_plan_generation_jobs_status ON plan_generation_jobs(status)"))
    connection.execute(text("INSERT INTO plan_generation_jobs VALUES(1,'queued',NULL)"))


def test_missing_covering_index_refuses_drop_then_upgrade_downgrade_preserve_rows():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        seed(connection)
        with Operations.context(MigrationContext.configure(connection)):
            with pytest.raises(RuntimeError, match="covering index required"):
                migration().upgrade()
            assert "ix_plan_generation_jobs_status" in {x["name"] for x in inspect(connection).get_indexes("plan_generation_jobs")}
            connection.execute(text("CREATE INDEX ix_plan_jobs_status_deadline ON plan_generation_jobs(status,generation_deadline_at)"))
            migration().upgrade()
            assert {x["name"] for x in inspect(connection).get_indexes("plan_generation_jobs")} == {"ix_plan_jobs_status_deadline"}
            assert connection.execute(text("SELECT id FROM plan_generation_jobs WHERE status='queued'")).scalar_one() == 1
            migration().downgrade()
            assert len(inspect(connection).get_indexes("plan_generation_jobs")) == 2
    engine.dispose()


def test_actual_postgres_status_query_uses_composite_prefix_and_roundtrip_preserves_history():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires PostgreSQL (TEST_DATABASE_URL); the test works in its own schema, rolled back")
    engine = create_engine(url)
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            assert "test" in connection.execute(text("select current_database()")).scalar_one()
            schema = "status_index_" + uuid4().hex
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            connection.execute(text(f"SET LOCAL search_path TO {schema}"))
            seed(connection)
            connection.execute(text("CREATE INDEX ix_plan_jobs_status_deadline ON plan_generation_jobs(status,generation_deadline_at)"))
            with Operations.context(MigrationContext.configure(connection)):
                migration().upgrade()
                connection.execute(text("SET LOCAL enable_seqscan=off"))
                plan = "\n".join(connection.execute(text("EXPLAIN SELECT id FROM plan_generation_jobs WHERE status='queued'")).scalars())
                assert "ix_plan_jobs_status_deadline" in plan, plan
                assert "ix_plan_generation_jobs_status" not in plan
                assert connection.execute(text("SELECT id FROM plan_generation_jobs WHERE status='queued'")).scalar_one() == 1
                migration().downgrade()
                assert {x["name"] for x in inspect(connection).get_indexes("plan_generation_jobs")} >= {"ix_plan_generation_jobs_status", "ix_plan_jobs_status_deadline"}
        finally:
            transaction.rollback()
    engine.dispose()
