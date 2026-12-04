"""Every key v1211 builds is declared by the ORM model of its table.

The ORM-built test schema (tests/fixture_schema.create_tables) is what most of
the suite runs on. An identity that only the migration held would be absent
there, so a writer's insert-if-absent (ON CONFLICT on that key) would fail and a
duplicate would pass unseen. Name, columns, uniqueness and predicate must match.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import app.models  # noqa: F401  (registers every table)
from app.db.database import Base

_MIGRATION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "v1211_identity_and_sweep_indexes.py"
# No ORM model maps this archive table; the migration alone owns its index.
_UNMAPPED = {"superseded_task_backfill_archive"}


def _indexes():
    spec = importlib.util.spec_from_file_location("_v1211", _MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._INDEXES


def test_every_v1211_key_is_declared_with_the_same_shape():
    missing = []
    for name, table, columns, unique, predicate, _probe in _indexes():
        if table in _UNMAPPED:
            assert table not in Base.metadata.tables, f"{table} is mapped now; declare {name} on it"
            continue
        declared = {ix.name: ix for ix in Base.metadata.tables[table].indexes}
        index = declared.get(name)
        if index is None:
            missing.append(f"{table}.{name}")
            continue
        assert [c.name for c in index.columns] == columns, name
        assert bool(index.unique) == unique, name
        where = index.dialect_options["postgresql"].get("where")
        assert (str(where) if where is not None else None) == predicate, name
    assert not missing, f"declared only by the migration: {missing}"
