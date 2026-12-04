"""v1165 fills the NULL display switches of stored plan_visibility_rules rows (OM-86 / E5-13).

Runs the revision's upgrade and downgrade on a real SQLite table with the live column definitions
(no defaults). The PostgreSQL `SET DEFAULT` statements are PG-gated.
"""
import importlib.util
from pathlib import Path

from sqlalchemy import create_engine, text

from app.models.plan_visibility import PlanVisibilityRule
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1165_visibility_switch_defaults.py"
SWITCHES = ("show_today", "show_rest_days", "phase_unlock_mode", "require_doctor_approval",
            "auto_lock_on_red_flag", "is_locked")


def _migration():
    spec = importlib.util.spec_from_file_location("v1165", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(direction):
    migration = _migration()
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE plan_visibility_rules (id INTEGER PRIMARY KEY, show_today BOOLEAN, "
            "show_rest_days BOOLEAN, phase_unlock_mode VARCHAR(30), require_doctor_approval BOOLEAN, "
            "auto_lock_on_red_flag BOOLEAN, is_locked BOOLEAN)"
        ))
        conn.execute(text("INSERT INTO plan_visibility_rules (id) VALUES (1)"))  # the engine's NULL row
        conn.execute(text(
            "INSERT INTO plan_visibility_rules VALUES (2, 0, 0, 'auto_time', 0, 0, 1)"  # a doctor's choices
        ))
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        if direction == "down":
            migration.downgrade()
        return {r[0]: r._mapping for r in conn.execute(text("SELECT * FROM plan_visibility_rules"))}


def test_upgrade_gives_a_null_row_the_models_defaults():
    row = _run("up")[1]
    for key in SWITCHES:
        assert row[key] == PlanVisibilityRule.__table__.c[key].default.arg, key


def test_upgrade_keeps_every_value_someone_chose():
    row = _run("up")[2]
    assert (row["show_today"], row["show_rest_days"], row["phase_unlock_mode"], row["is_locked"]) == (0, 0, "auto_time", 1)


def test_the_literals_are_the_models_defaults():
    migration = _migration()
    assert set(migration.SWITCH_DEFAULTS) == set(SWITCHES)
    for key, literal in migration.SWITCH_DEFAULTS.items():
        default = PlanVisibilityRule.__table__.c[key].default.arg
        expected = ("true" if default else "false") if isinstance(default, bool) else f"'{default}'"
        assert literal == expected, key


def test_downgrade_runs_and_keeps_the_backfill():
    rows = _run("down")
    assert rows[1]["show_rest_days"] == 1
