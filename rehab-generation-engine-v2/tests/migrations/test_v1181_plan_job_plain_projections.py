"""v1181 adds the job's two plain result projections (HX L-36, F-08); up and down are idempotent.

SQLite: the revision's own upgrade/downgrade on a real plan_generation_jobs table built
from the model minus the two columns; each direction runs twice.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from app.models.plan_generation_job import PlanGenerationJob

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1181_plan_job_escalation_level.py"
NEW = {"escalation_level", "media_registry_ids"}


def _migration():
    spec = importlib.util.spec_from_file_location("v1181", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _columns(conn) -> set[str]:
    return {c["name"] for c in inspect(conn).get_columns("plan_generation_jobs")}


def _run(conn, step):
    migration = _migration()
    migration.op = Operations(MigrationContext.configure(conn))
    getattr(migration, step)()


def test_upgrade_and_downgrade_are_idempotent_and_keep_rows():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        # The pre-v1181 shape that matters here: a job row with its result.
        conn.execute(text(
            "CREATE TABLE plan_generation_jobs (id VARCHAR(64) PRIMARY KEY, status VARCHAR(32), "
            "verdict VARCHAR(40), result_json BLOB)"
        ))
        conn.execute(text(
            "INSERT INTO plan_generation_jobs VALUES ('j1', 'succeeded', 'proceed', x'00')"
        ))
        assert not NEW & _columns(conn)

        _run(conn, "upgrade")
        _run(conn, "upgrade")
        assert NEW <= _columns(conn)
        assert conn.execute(text(
            "SELECT escalation_level, media_registry_ids FROM plan_generation_jobs"
        )).one() == (None, None), "rows written before keep NULL (read through the result)"

        _run(conn, "downgrade")
        _run(conn, "downgrade")
        assert not NEW & _columns(conn)
        assert conn.execute(text("SELECT id FROM plan_generation_jobs")).scalar() == "j1"


def test_the_columns_match_the_model():
    migration = _migration()
    assert set(migration.COLUMNS) == NEW
    for name in NEW:
        assert PlanGenerationJob.__table__.c[name].nullable


def test_the_chain_has_one_head():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1
