"""v1224 corrects only job-limit stops written transient, once, and downgrades exactly."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "v1224_job_limit_stop_is_not_transient.py"
ROWS = [  # id, status, outcome, error_code, failure_class -> expected after upgrade
    ("706f", "succeeded", "stopped_technical", "GENERATION_DRAFT_JOB_LIMIT", "transient", "validation"),
    ("svc", "succeeded", "stopped_technical", "GENERATION_DRAFT_SERVICE_UNAVAILABLE", "transient", "transient"),
    ("done", "succeeded", "completed_four_language", None, None, None),
    ("fail", "failed", None, "GENERATION_DRAFT_JOB_LIMIT", "transient", "transient"),
    ("new", "succeeded", "stopped_technical", "GENERATION_DRAFT_JOB_LIMIT", "validation", "validation"),
]


def _migration():
    spec = importlib.util.spec_from_file_location("v1224", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_upgrade_corrects_only_job_limit_stops_once_and_downgrade_is_the_exact_inverse():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE plan_generation_jobs (id VARCHAR(36) PRIMARY KEY, status VARCHAR(32), "
                          "outcome VARCHAR(32), error_code VARCHAR(80), failure_class VARCHAR(32))"))
        for row in ROWS:
            conn.execute(text("INSERT INTO plan_generation_jobs VALUES (:i,:s,:o,:e,:f)"),
                         dict(zip("isoef", row[:5])))
        migration = _migration()
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        got = dict(conn.execute(text("SELECT id, failure_class FROM plan_generation_jobs")).fetchall())
        assert got == {row[0]: row[5] for row in ROWS}
        assert migration.correct(conn) == 0  # idempotent
        migration.downgrade()
        back = dict(conn.execute(text("SELECT id, failure_class FROM plan_generation_jobs")).fetchall())
        assert back["706f"] == "transient" and back["svc"] == "transient" and back["fail"] == "transient"
