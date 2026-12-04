"""Regression test for v1014_embedding_vector_normalize.

Runs the migration's OWN ``_normalize_embedding_vector_sql`` (imported from the
migration file -- single source of truth) against an isolated probe table and
proves all three branches:

  * pgvector ``vector(1536)`` column -> converted to REAL[], data preserved,
    IVFFlat index dropped, and the reader's ``len(vec) == 1536`` check now passes
    (it returns a Python list instead of a pgvector string). Skipped where
    pgvector is unavailable.
  * already ``REAL[]`` -> no-op, data preserved.
  * column absent -> added as ``REAL[]``.

Postgres-only (matches test_schema_drift_gate.py gating).
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

_PG_TEST_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not _PG_TEST_URL,
    reason="embedding_vector normalize requires Postgres (TEST_DATABASE_URL)",
)

DIM = 1536
_TABLE = "_probe_gc_v1014"


def _load_normalize_sql():
    """Import the migration's table-parameterized SQL helper by file path."""
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "v1014_embedding_vector_normalize.py"
    )
    spec = importlib.util.spec_from_file_location("mig_v1014_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod._normalize_embedding_vector_sql


_normalize_sql = _load_normalize_sql()


def _vals():
    return [0.001 * (i % 7) for i in range(DIM)]


def _array_literal(vals):
    # Exactly how the application builds the bind value for the writer.
    return "{" + ",".join(str(v) for v in vals) + "}"


def _udt(conn) -> str | None:
    return conn.execute(
        text(
            "SELECT udt_name FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = 'embedding_vector'"
        ),
        {"t": _TABLE},
    ).scalar()


def _drop(eng):
    with eng.begin() as c:
        c.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))


def test_converts_vector_column_to_real_array():
    vals = _vals()
    eng = create_engine(_PG_TEST_URL)
    try:
        with eng.begin() as c:
            try:
                c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            except Exception as exc:  # noqa: BLE001
                pytest.skip(f"pgvector not available: {exc}")
            c.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
            c.execute(
                text(
                    f"CREATE TABLE {_TABLE} "
                    f"(chunk_id text primary key, embedding_vector vector({DIM}))"
                )
            )
            c.execute(
                text(
                    f"CREATE INDEX ix_{_TABLE}_embedding ON {_TABLE} "
                    f"USING ivfflat (embedding_vector vector_cosine_ops) WITH (lists = 1)"
                )
            )
            # Write the app's way: a Postgres array literal cast to REAL[], assigned
            # into the vector column (pgvector's real[]->vector assignment cast).
            c.execute(
                text(
                    f"INSERT INTO {_TABLE} (chunk_id, embedding_vector) "
                    f"VALUES ('a', CAST(:v AS REAL[]))"
                ),
                {"v": _array_literal(vals)},
            )

            # Precondition: column is the pgvector vector type and the read is a string.
            assert _udt(c) == "vector"
            pre = c.execute(
                text(f"SELECT embedding_vector FROM {_TABLE} WHERE chunk_id='a'")
            ).scalar()
            assert isinstance(pre, str)  # the bug: a vector reads back as a string

            # Run the migration's exact normalize SQL.
            c.execute(text(_normalize_sql(_TABLE)))

            # Postcondition: REAL[], index gone, data preserved, reader keeps the row.
            assert _udt(c) == "_float4"
            idx = c.execute(
                text("SELECT 1 FROM pg_indexes WHERE indexname = :n"),
                {"n": f"ix_{_TABLE}_embedding"},
            ).scalar()
            assert idx is None
            row = c.execute(
                text(f"SELECT embedding_vector FROM {_TABLE} WHERE embedding_vector IS NOT NULL")
            ).first()
            v = row.embedding_vector
            assert isinstance(v, list)
            assert len(v) == DIM
            assert [round(x, 4) for x in v[:3]] == [round(x, 4) for x in vals[:3]]
    finally:
        _drop(eng)
        eng.dispose()


def test_real_array_column_is_noop():
    vals = _vals()
    eng = create_engine(_PG_TEST_URL)
    try:
        with eng.begin() as c:
            c.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
            c.execute(
                text(f"CREATE TABLE {_TABLE} (chunk_id text primary key, embedding_vector REAL[])")
            )
            c.execute(
                text(
                    f"INSERT INTO {_TABLE} (chunk_id, embedding_vector) "
                    f"VALUES ('a', CAST(:v AS REAL[]))"
                ),
                {"v": _array_literal(vals)},
            )
            assert _udt(c) == "_float4"

            c.execute(text(_normalize_sql(_TABLE)))

            assert _udt(c) == "_float4"  # unchanged
            row = c.execute(
                text(f"SELECT embedding_vector FROM {_TABLE} WHERE chunk_id='a'")
            ).first()
            assert isinstance(row.embedding_vector, list)
            assert len(row.embedding_vector) == DIM
    finally:
        _drop(eng)
        eng.dispose()


def test_missing_column_is_added_as_real_array():
    eng = create_engine(_PG_TEST_URL)
    try:
        with eng.begin() as c:
            c.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
            c.execute(text(f"CREATE TABLE {_TABLE} (chunk_id text primary key)"))
            assert _udt(c) is None  # no embedding_vector column

            c.execute(text(_normalize_sql(_TABLE)))

            assert _udt(c) == "_float4"  # added as REAL[]
    finally:
        _drop(eng)
        eng.dispose()
