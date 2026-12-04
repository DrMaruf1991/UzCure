"""Registry references are held by the database; one index serves exercise_id (R16, R17).

ISOLATED-PG on the migrated schema. Deployed v1208/v1210 (staging read-only,
2026-10-09): exercise_registry_embedding.exercise_id and the progression
references next_exercise_id / prerequisite_exercise_id had no foreign key, and
exercise_library carried two indexes on exercise_id (the unique constraint's and
a redundant ix_exercise_library_exercise_id).

Lifecycle: a registry row is retired (is_active=false), never deleted while
referenced. The database must refuse the delete, not propagate it, and must
accept a progression chain loaded in any order within one transaction.
"""
from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.skipif(
    "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""), reason="Requires isolated PostgreSQL"
)

_ROW = "INSERT INTO exercise_library (exercise_id, canonical_name, specialty{cols}) VALUES (:id, 'synthetic', 'msk'{vals})"


@pytest.fixture
def conn():
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    with engine.connect() as connection:
        tx = connection.begin()
        try:
            yield connection
        finally:
            tx.rollback()
    engine.dispose()


def _row(conn, exercise_id, **refs):
    cols = "".join(f", {k}" for k in refs)
    vals = "".join(f", :{k}" for k in refs)
    conn.execute(text(_ROW.format(cols=cols, vals=vals)), {"id": exercise_id, **refs})


def test_exercise_id_has_exactly_one_index_and_it_is_unique(conn):
    rows = conn.execute(text(
        "SELECT i.indexrelid::regclass::text, i.indisunique FROM pg_index i "
        "WHERE i.indrelid = 'exercise_library'::regclass AND i.indnatts = 1 "
        "AND (SELECT attname FROM pg_attribute WHERE attrelid = i.indrelid AND attnum = i.indkey[0]) = 'exercise_id'"
    )).all()
    assert rows == [("exercise_library_exercise_id_key", True)], rows


def test_an_embedding_names_an_existing_registry_row(conn):
    with pytest.raises(IntegrityError) as refused:
        with conn.begin_nested():
            conn.execute(text(
                "INSERT INTO exercise_registry_embedding (exercise_id, registry_content_sha256, embedding_model, "
                "preprocessing_version, dims, vector) VALUES ('NO_SUCH_ROW', repeat('a', 64), 'm', 'v', 3, '[0,0,1]')"
            ))
    assert "fk_registry_embedding_exercise" in str(refused.value)


def test_a_registry_row_with_an_embedding_is_not_deleted(conn):
    _row(conn, "SYN_EMB_001")
    conn.execute(text(
        "INSERT INTO exercise_registry_embedding (exercise_id, registry_content_sha256, embedding_model, "
        "preprocessing_version, dims, vector) VALUES ('SYN_EMB_001', repeat('a', 64), 'm', 'v', 3, '[0,0,1]')"
    ))
    with pytest.raises(IntegrityError) as refused:
        with conn.begin_nested():
            conn.execute(text("DELETE FROM exercise_library WHERE exercise_id = 'SYN_EMB_001'"))
    assert "fk_registry_embedding_exercise" in str(refused.value)


def test_a_progression_chain_loads_in_any_order_and_must_resolve_at_commit(conn):
    with conn.begin_nested():  # referrer first, target second: checked at commit
        conn.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        _row(conn, "SYN_PROG_A", next_exercise_id="SYN_PROG_B")
        _row(conn, "SYN_PROG_B", prerequisite_exercise_id="SYN_PROG_A")
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))  # the commit-time check, now: passes
    with pytest.raises(IntegrityError) as refused:
        with conn.begin_nested():
            conn.execute(text("SET CONSTRAINTS ALL DEFERRED"))
            _row(conn, "SYN_PROG_C", next_exercise_id="NO_SUCH_ROW")
            conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert "fk_registry_next_exercise" in str(refused.value)
    with pytest.raises(IntegrityError) as refused:
        with conn.begin_nested():
            conn.execute(text("SET CONSTRAINTS ALL DEFERRED"))
            conn.execute(text("DELETE FROM exercise_library WHERE exercise_id = 'SYN_PROG_B'"))
            conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert "fk_registry_next_exercise" in str(refused.value)
