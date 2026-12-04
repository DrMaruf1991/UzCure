"""v1155 adds plan_generation_checkpoint_entries (DB-2): upgrade, downgrade, the refusal to drop
recorded entries, and parity with the ORM model. Real SQLite through alembic's operations."""
import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1155_plan_generation_checkpoint_entries.py"


def _migration():
    spec = importlib.util.spec_from_file_location("v1155", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(conn, fn):
    migration = _migration()
    migration.op = Operations(MigrationContext.configure(conn))
    getattr(migration, fn)()


def _engine():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE plan_generation_jobs (id VARCHAR(36) PRIMARY KEY)"))
    return engine


def test_upgrade_creates_the_table_the_model_maps_and_downgrade_removes_it():
    from app.models.plan_generation_checkpoint_entry import PlanGenerationCheckpointEntry

    engine = _engine()
    with engine.begin() as conn:
        _run(conn, "upgrade")
        columns = {c["name"] for c in inspect(conn).get_columns("plan_generation_checkpoint_entries")}
        assert columns == {c.name for c in PlanGenerationCheckpointEntry.__table__.columns}
        assert {i["name"] for i in inspect(conn).get_indexes("plan_generation_checkpoint_entries")} >= {
            "ix_plan_generation_checkpoint_entries_job_id"
        }
        _run(conn, "downgrade")
        assert "plan_generation_checkpoint_entries" not in inspect(conn).get_table_names()
        _run(conn, "upgrade")  # and up again
        assert "plan_generation_checkpoint_entries" in inspect(conn).get_table_names()


def test_downgrade_refuses_while_entries_are_recorded():
    engine = _engine()
    with engine.begin() as conn:
        _run(conn, "upgrade")
        conn.execute(text("INSERT INTO plan_generation_jobs VALUES ('j')"))
        conn.execute(
            text("INSERT INTO plan_generation_checkpoint_entries (job_id, entry_key, state, value) VALUES ('j', 'llm:a:1', 'pending', x'00')")
        )
        with pytest.raises(RuntimeError, match="recorded paid"):
            _run(conn, "downgrade")
        assert "plan_generation_checkpoint_entries" in inspect(conn).get_table_names()


def test_one_head():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory(str(ROOT / "alembic"))
    assert len(script.get_heads()) == 1
    assert "v1155_plan_generation_checkpoint_entries" in {r.revision for r in script.walk_revisions()}


def test_postgres_upgrade_gives_the_entries_the_job_scoped_row_policy():
    """PG gate: the migrated table carries RLS like plan_generation_calls. Runs under TEST_DATABASE_URL."""
    from tests.migrations.test_schema_drift_gate import _PG_TEST_URL, _throwaway_migrated_db

    if not _PG_TEST_URL:
        pytest.skip("requires isolated test PostgreSQL")
    with _throwaway_migrated_db() as (url, _):
        with create_engine(url).begin() as db:
            enabled = db.execute(
                text("SELECT relrowsecurity FROM pg_class WHERE relname = 'plan_generation_checkpoint_entries'")
            ).scalar_one()
            policies = db.execute(
                text("SELECT count(*) FROM pg_policies WHERE tablename = 'plan_generation_checkpoint_entries'")
            ).scalar_one()
    assert enabled is True and policies >= 1
