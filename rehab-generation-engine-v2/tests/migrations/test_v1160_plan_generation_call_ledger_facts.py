"""v1160 adds the call ledger's plain accounting columns (LM-21, OM-44, OM-46, C-C5):
upgrade, downgrade, re-upgrade, existing rows kept, and parity with the ORM model.
Real SQLite through alembic's operations."""

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1160_plan_generation_call_ledger_facts.py"
NEW = {"logical_call", "fallback_reason", "requested_service_tier", "served_service_tier", "result_consumed"}


def _migration():
    spec = importlib.util.spec_from_file_location("v1160", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(conn, fn):
    migration = _migration()
    migration.op = Operations(MigrationContext.configure(conn))
    getattr(migration, fn)()


def _columns(conn):
    return {c["name"] for c in inspect(conn).get_columns("plan_generation_calls")}


def test_upgrade_adds_the_columns_the_model_maps_and_downgrade_removes_them():
    from app.models.plan_generation_call import PlanGenerationCall

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE plan_generation_calls (id INTEGER PRIMARY KEY, job_id VARCHAR(36) NOT NULL, "
            "stage VARCHAR(40) NOT NULL, outcome VARCHAR(16) NOT NULL)"
        ))
        conn.execute(text(
            "INSERT INTO plan_generation_calls (job_id, stage, outcome) VALUES ('j', 'assess_patient_context', 'completed')"
        ))
        before = _columns(conn)
        _run(conn, "upgrade")
        assert _columns(conn) - before == NEW
        assert NEW <= {c.name for c in PlanGenerationCall.__table__.columns}
        row = conn.execute(text("SELECT job_id, logical_call, result_consumed FROM plan_generation_calls")).one()
        assert tuple(row) == ("j", None, None), "existing rows are kept, the new facts unknown"
        _run(conn, "downgrade")
        assert _columns(conn) == before
        assert conn.execute(text("SELECT count(*) FROM plan_generation_calls")).scalar() == 1
        _run(conn, "upgrade")  # and up again
        assert _columns(conn) - before == NEW


def test_one_head():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory(str(ROOT / "alembic"))
    assert len(script.get_heads()) == 1
    assert "v1160_plan_generation_call_ledger_facts" in {r.revision for r in script.walk_revisions()}
