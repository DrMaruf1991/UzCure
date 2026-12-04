"""At the migration head neither ai_consents nor retired_consent_records exists.

The host's expectation of the assembled schema after the patient AI-consent removal (owner decision
2026-10-09). The table was created by v083 as `ai_consents`; engine v1213 renamed it in place (same
rows, same oid) to `retired_consent_records`; engine v1214_drop_ai_consent_table, chained right after
v1213, drops it. This host branch removed every reader and writer of the table (models, GDPR export
and erasure, consent-history route, about-safety section), so a head WITHOUT v1214 would leave an
orphan table of consent rows that nothing serves or erases.

The tests below are not vacuous while v1214 is absent: the chain checks fail on an engine whose
chain stops at v1213 (measured: assembled with engine b90074c, 4 of them fail), and the PostgreSQL
check reads the migrated gate database (TEST_DATABASE_URL, TEST_SCHEMA_SOURCE=migrated).

Expected post-head state: `ai_consents` absent, `retired_consent_records` absent,
`patient_consent_records` (the legal/data consents that stay) present.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[2]
DROP = "v1214_drop_ai_consent_table"
RETIRE = "v1213_research_consent_retirement"
GONE = ("ai_consents", "retired_consent_records")
KEPT = "patient_consent_records"


def _script() -> ScriptDirectory:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    return ScriptDirectory.from_config(config)


def test_the_drop_follows_the_retirement_directly():
    script = _script()
    drop = script.get_revision(DROP)  # raises when the revision is absent
    assert drop is not None, f"{DROP} is not in the chain"
    assert drop.down_revision == RETIRE, drop.down_revision


def test_the_single_head_descends_from_the_drop():
    script = _script()
    heads = script.get_heads()
    assert len(heads) == 1, heads
    lineage = {rev.revision for rev in script.iterate_revisions(heads[0], "base")}
    assert DROP in lineage, f"head {heads[0]} does not include {DROP}"


def test_no_later_revision_brings_the_table_back():
    script = _script()
    head = script.get_heads()[0]
    later = [rev for rev in script.iterate_revisions(head, DROP) if rev.revision != DROP]
    pattern = re.compile(r"\b(?:%s)\b" % "|".join(GONE))
    offenders = [rev.revision for rev in later if pattern.search(Path(rev.path).read_text(encoding="utf-8"))]
    assert offenders == [], offenders


def test_the_drop_upgrade_removes_the_table_and_keeps_the_other_consents():
    """The revision's own upgrade, executed (SQLite), with a table shaped as v1213 leaves it."""
    module = _script().get_revision(DROP).module
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE patients (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql(
            "CREATE TABLE retired_consent_records (id INTEGER PRIMARY KEY, "
            "patient_id INTEGER REFERENCES patients(id), retired_choices_audit JSON)")
        conn.exec_driver_sql(f"CREATE TABLE {KEPT} (id INTEGER PRIMARY KEY, patient_id INTEGER)")
        conn.exec_driver_sql("INSERT INTO patients VALUES (1)")
        conn.exec_driver_sql("INSERT INTO retired_consent_records VALUES (1, 1, '{}')")
        conn.exec_driver_sql(f"INSERT INTO {KEPT} VALUES (1, 1)")
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
        tables = set(sa.inspect(conn).get_table_names())
        assert not set(GONE) & tables, tables
        assert KEPT in tables
        assert conn.exec_driver_sql(f"SELECT count(*) FROM {KEPT}").scalar() == 1


TEST_URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest.mark.skipif(
    "postgresql" not in TEST_URL or os.environ.get("TEST_SCHEMA_SOURCE") != "migrated",
    reason="requires the migrated PostgreSQL gate schema (TEST_DATABASE_URL, TEST_SCHEMA_SOURCE=migrated)",
)
def test_the_migrated_gate_database_holds_neither_table():
    engine = sa.create_engine(TEST_URL, future=True)
    try:
        with engine.connect() as conn:
            found = {name: conn.execute(sa.text("SELECT to_regclass(:n)"), {"n": f"public.{name}"}).scalar()
                     for name in (*GONE, KEPT)}
            version = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalars().all()
    finally:
        engine.dispose()
    assert version == _script().get_heads(), version
    assert {n: found[n] for n in GONE} == {n: None for n in GONE}, found
    assert found[KEPT] is not None, found
