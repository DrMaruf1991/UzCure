"""v1157: an insert that names no approval status is stored pending review; downgrade restores v832's default.

Runs the revision's upgrade and downgrade through alembic Operations on a real SQLite table.
"""
import importlib.util
from pathlib import Path

from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1157_registry_rows_unapproved_by_default.py"


def _migration():
    spec = importlib.util.spec_from_file_location("v1157", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _statuses(direction):
    migration = _migration()
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE exercise_library (id INTEGER PRIMARY KEY, exercise_id VARCHAR(100), "
            "approval_status VARCHAR(20) DEFAULT 'approved')"
        ))
        conn.execute(text("INSERT INTO exercise_library (id, exercise_id, approval_status) VALUES (1, 'KEPT', 'approved')"))
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        conn.execute(text("INSERT INTO exercise_library (id, exercise_id) VALUES (2, 'AFTER_UP')"))
        if direction == "down":
            migration.downgrade()
            conn.execute(text("INSERT INTO exercise_library (id, exercise_id) VALUES (3, 'AFTER_DOWN')"))
        return dict(conn.execute(text("SELECT exercise_id, approval_status FROM exercise_library")).all())


def test_upgrade_stores_an_unnamed_status_as_pending_review_and_keeps_rows():
    assert _statuses("up") == {"KEPT": "approved", "AFTER_UP": "pending_review"}


def test_downgrade_restores_the_previous_default():
    assert _statuses("down") == {"KEPT": "approved", "AFTER_UP": "pending_review", "AFTER_DOWN": "approved"}


def test_the_revision_continues_the_chain():
    migration = _migration()
    assert migration.revision == "v1157_registry_rows_unapproved_by_default"
    assert migration.down_revision
