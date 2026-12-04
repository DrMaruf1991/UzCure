"""v1158: seeded canonical names become the reviewed CSV names; an edited name is kept; downgrade restores.

Runs the revision's upgrade and downgrade on a real SQLite table.
"""
import importlib.util
import json
from pathlib import Path

from sqlalchemy import create_engine, text
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1158_registry_canonical_names_follow_the_reviewed_source.py"


def _migration():
    spec = importlib.util.spec_from_file_location("v1158", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(*directions):
    migration = _migration()
    pairs = migration.names()
    first, second = sorted(pairs)[:2]
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE exercise_library (exercise_id VARCHAR(100), canonical_name VARCHAR(300))"))
        rows = [(first, pairs[first][0]), (second, "Edited by a person"), ("UNLISTED_001", "Unlisted → name")]
        for row in rows:
            conn.execute(text("INSERT INTO exercise_library VALUES (:a, :b)"), {"a": row[0], "b": row[1]})
        migration.op = Operations(MigrationContext.configure(conn))
        for direction in directions:
            getattr(migration, direction)()
        stored = dict(conn.execute(text("SELECT exercise_id, canonical_name FROM exercise_library")).all())
    return pairs, first, second, stored


def test_upgrade_replaces_only_the_seeded_name_and_is_idempotent():
    pairs, first, second, stored = _run("upgrade", "upgrade")
    assert stored == {first: pairs[first][1], second: "Edited by a person", "UNLISTED_001": "Unlisted → name"}


def test_downgrade_restores_the_seeded_name():
    pairs, first, second, stored = _run("upgrade", "downgrade")
    assert stored == {first: pairs[first][0], second: "Edited by a person", "UNLISTED_001": "Unlisted → name"}


def test_the_data_file_holds_the_21_measured_pairs():
    pairs = _migration().names()
    assert len(pairs) == 21
    assert sum("\u2192" in seeded for seeded, _ in pairs.values()) == 14
    assert all("\u2192" not in reviewed for _, reviewed in pairs.values())
