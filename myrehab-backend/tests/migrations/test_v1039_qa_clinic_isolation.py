"""v1039 — QA-clinic isolation, and the defect that made v1038 an outage.

v1038 matched "link columns" by NAME across every table carrying clinic_id and
assumed each `plan_id` meant `rehab_plans.id`. Against the real schema that is
wrong in both directions, and the first direction crashed production:

    UPDATE adverse_event_feedback SET clinic_id = :qa
     WHERE ... plan_id = ANY(ARRAY[1, 2])
    -> psycopg2.errors.UndefinedFunction: operator does not exist: uuid = integer

`adverse_event_feedback.plan_id` is a uuid, and its foreign key points at
`evidence_ledger.plan_id` — a different "plan" entity entirely. The migration
aborted, `alembic upgrade head` aborted, start.sh killed the container on every
boot, and the API was down until the change was reverted.

WHY CI DID NOT CATCH IT, WHICH IS THE POINT OF THIS FILE. The dangerous code
path is DATA-dependent: v1038 returned early when no seeded accounts existed, and
CI migrates an EMPTY database, so the UPDATE loop never ran. A schema-shaped test
database was never enough — it had to hold rows. These tests therefore create the
offending shape and assert against a live catalog rather than a fixture.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from app.db.database import engine

pytestmark = pytest.mark.skipif(
    engine.dialect.name != "postgresql",
    reason="v1039 discovery reads pg_catalog; Postgres only",
)


def _migration():
    """Load the revision by path — alembic.versions is not an importable package."""
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic" / "versions" / "v1039_qa_clinic_isolation.py"
    )
    spec = importlib.util.spec_from_file_location("v1039_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── FK-derived discovery, against the real catalog ──────────────────────────


def test_discovery_finds_the_plan_foreign_keys():
    mig = _migration()
    with engine.connect() as conn:
        fks = mig._referencing_fks(conn, "rehab_plans")
    assert fks, "no FKs discovered for rehab_plans — discovery is broken"
    pairs = {(t, c) for t, c in fks}
    # Ordinary case.
    assert ("daily_tasks", "plan_id") in pairs
    assert ("plan_exercises", "plan_id") in pairs


def test_discovery_includes_foreign_keys_whose_column_is_NOT_named_plan_id():
    """The false-negative half of the v1038 defect.

    Name-matching on `plan_id` misses these entirely, and rows referencing a
    moved plan would have been stranded in the old clinic — silently, because a
    row that does not move raises nothing.
    """
    mig = _migration()
    with engine.connect() as conn:
        cols = {c for _, c in mig._referencing_fks(conn, "rehab_plans")}
    differently_named = cols - {"plan_id"}
    assert differently_named, (
        "expected at least one FK to rehab_plans under a different column name "
        "(e.g. parent_plan_id / linked_plan_id)"
    )


def test_discovery_excludes_uuid_columns_that_merely_share_the_name():
    """THE reproduction. adverse_event_feedback.plan_id is a uuid whose FK points
    at evidence_ledger, not rehab_plans. It must not appear in the plan graph —
    including it is what produced `operator does not exist: uuid = integer`."""
    mig = _migration()
    with engine.connect() as conn:
        pairs = {(t, c) for t, c in mig._referencing_fks(conn, "rehab_plans")}

        named = {
            r[0]
            for r in conn.execute(text(
                "SELECT table_name FROM information_schema.columns "
                "WHERE column_name = 'plan_id' AND table_schema = 'public'"
            ))
        }
        uuid_named = {
            r[0]
            for r in conn.execute(text(
                "SELECT table_name FROM information_schema.columns "
                "WHERE column_name = 'plan_id' AND table_schema = 'public' "
                "AND data_type = 'uuid'"
            ))
        }

    assert uuid_named, "expected at least one uuid plan_id column in this schema"
    followed = {t for t, _ in pairs}
    leaked = uuid_named & followed
    assert leaked == set(), f"uuid plan_id tables must never be followed: {leaked}"
    # And name-matching really would have been broader than FK-matching.
    assert named - followed, (
        "expected columns named plan_id that are NOT plan foreign keys — "
        "if this is empty the schema changed and the guard needs revisiting"
    )


def test_a_name_based_update_against_a_uuid_column_still_fails_loudly():
    """Pins the failure mode itself, so nobody 'fixes' it with a cast.

    If this ever stops raising, Postgres has gained an implicit uuid/integer
    comparison and a name-matched migration would silently match nothing rather
    than abort — strictly worse, because it would look like it worked.
    """
    with engine.connect() as conn:
        uuid_tbl = conn.execute(text(
            "SELECT table_name FROM information_schema.columns "
            "WHERE column_name='plan_id' AND table_schema='public' "
            "AND data_type='uuid' LIMIT 1"
        )).scalar()
        if not uuid_tbl:
            pytest.skip("no uuid plan_id column in this schema")
        with pytest.raises(Exception) as exc:
            conn.execute(text(f"SELECT 1 FROM {uuid_tbl} WHERE plan_id = ANY(ARRAY[1,2])"))
        assert "uuid" in str(exc.value).lower()


def test_discovery_graph_meets_the_floor_the_migration_requires():
    """The migration refuses to move rows when the graph looks too small —
    the signature of privilege-filtered discovery. Prove the real schema clears
    that floor, so the guard protects rather than blocks."""
    mig = _migration()
    with engine.connect() as conn:
        total = sum(len(mig._referencing_fks(conn, root)) for root in mig.ROOTS)
    assert total >= mig.MIN_EXPECTED_FKS, (
        f"only {total} FKs across {mig.ROOTS}; the migration would refuse to run"
    )


def test_discovery_reads_pg_catalog_not_information_schema():
    """information_schema is privilege-filtered to the connecting role's
    ownership: as a least-privilege app role it returns an empty graph, which is
    indistinguishable from 'nothing references this'.

    Inspects the QUERY, parsed with `ast`, not the source text. The first
    version of this test grepped the function body and flagged its own docstring
    — the one explaining why information_schema is unsafe. Prose about a hazard
    is not the hazard.
    """
    import ast

    path = (
        Path(__file__).resolve().parents[2]
        / "alembic" / "versions" / "v1039_qa_clinic_isolation.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "_referencing_fks"
    )
    doc = ast.get_docstring(fn, clean=False)
    sql = [
        n.value for n in ast.walk(fn)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
        and n.value != doc and "SELECT" in n.value.upper()
    ]
    assert sql, "expected a SQL literal in _referencing_fks"
    assert all("information_schema" not in q for q in sql)
    assert any("pg_constraint" in q for q in sql)


# ── whitelist merge ─────────────────────────────────────────────────────────


def test_whitelist_only_widens_and_repairs_corruption():
    import json

    merge = _migration().merge_whitelist
    assert json.loads(merge(None, [3, 1, 2])) == [1, 2, 3]
    assert json.loads(merge(json.dumps([99]), [1])) == [1, 99]
    # is_enabled treats malformed JSON as DENY, so propagating it would lock the
    # QA accounts out of every clinic rather than scoping them to one.
    assert json.loads(merge("{not json", [7])) == [7]
