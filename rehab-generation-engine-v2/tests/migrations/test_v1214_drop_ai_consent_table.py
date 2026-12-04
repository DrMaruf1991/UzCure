"""v1214: the patient AI-consent table is dropped, and the downgrade rebuilds exactly what v1213 left.

Owner decision 2026-10-09: the patient AI-consent feature is removed end to end; the doctor's
confirmation of a plan is the gate. v1213 renamed ai_consents to retired_consent_records in place;
v1214 drops it. Rows come back only from the pre-deploy pg_dump (`pg_restore --data-only`).

- SQLite (always runs): the revision follows v1213 and is the only head; upgrade drops the table and
  its rows and touches no other table (patient_consent_records stays with its rows); downgrade
  rebuilds the v1213 columns, empty; upgrade again drops it.
- PostgreSQL (TEST_DATABASE_URL, the deploy's NOSUPERUSER/NOBYPASSRLS migration role): at v1213 the
  table carries its rows, sequence, indexes, foreign keys, FORCE RLS and policies; `upgrade v1214`
  removes exactly those catalog objects; `downgrade v1213` restores the whole catalog (columns,
  defaults, constraints, indexes, policies with their roles, RLS flags, grants) byte for byte, empty.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

from tests.migrations._deploy_role_database import (
    PG_TEST_URL,
    alembic_as_owner,
    catalog,
    deploy_role_database,
)

BEFORE = "v1213_research_consent_retirement"
REVISION = "v1214_drop_ai_consent_table"
TABLE = "retired_consent_records"
ROOT = Path(__file__).resolve().parents[2]
_PATH = ROOT / "alembic" / "versions" / f"{REVISION}.py"

V1213_COLUMNS = {
    "id", "patient_id", "consent_version", "consent_text_hash", "ip_address", "user_agent",
    "consented_at", "updated_at", "is_withdrawn", "withdrawn_at", "withdrawal_reason", "clinic_id",
    "retired_choices_audit",
}


def _migration():
    spec = importlib.util.spec_from_file_location("v1214", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_revision_follows_v1213_is_in_the_head_lineage_and_names_only_the_consent_table():
    migration = _migration()
    assert (migration.revision, migration.down_revision) == (REVISION, BEFORE)
    assert (migration.TABLE, migration.ORIGINAL) == (TABLE, "ai_consents")
    # Later revisions may follow it (v1215_audit_logs_append_only); the head must descend from it.
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    head = (ROOT / "alembic" / "HEAD").read_text(encoding="utf-8").strip()
    lineage = {rev.revision for rev in ScriptDirectory.from_config(config).iterate_revisions(head, "base")}
    assert REVISION in lineage, head
    # The deploy step that makes the drop reversible is part of the revision's contract.
    doc = migration.__doc__
    assert "pg_dump" in doc and "--table=public.retired_consent_records" in doc
    assert "pg_restore --data-only" in doc


def test_sqlite_upgrade_drops_only_the_table_and_downgrade_rebuilds_its_v1213_columns_empty():
    migration = _migration()
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE clinics (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE patients (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO patients VALUES (7)")
        conn.exec_driver_sql(
            "CREATE TABLE retired_consent_records (id INTEGER PRIMARY KEY, patient_id INTEGER NOT NULL, "
            "clinic_id INTEGER, consent_version VARCHAR(20) NOT NULL, consent_text_hash VARCHAR(64), "
            "ip_address VARCHAR(45), user_agent VARCHAR(500), consented_at DATETIME NOT NULL, "
            "updated_at DATETIME, is_withdrawn BOOLEAN NOT NULL, withdrawn_at DATETIME, "
            "withdrawal_reason TEXT, retired_choices_audit JSON)")
        conn.exec_driver_sql(
            "INSERT INTO retired_consent_records (id, patient_id, consent_version, consented_at, is_withdrawn, "
            "retired_choices_audit) VALUES (1, 7, '1.0', '2026-01-01', 0, '{\"ai_plan_generation\": true}')")
        # Another consent, which stays.
        conn.exec_driver_sql("CREATE TABLE patient_consent_records (id INTEGER PRIMARY KEY, consent_type TEXT)")
        conn.exec_driver_sql("INSERT INTO patient_consent_records VALUES (1, 'DATA_PROCESSING')")
        tables_before = set(sa.inspect(conn).get_table_names())

        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        assert set(sa.inspect(conn).get_table_names()) == tables_before - {TABLE}
        assert conn.exec_driver_sql("SELECT consent_type FROM patient_consent_records").scalars().all() == [
            "DATA_PROCESSING"]
        migration.upgrade()  # idempotent on a database that never had it

        migration.downgrade()
        assert {c["name"] for c in sa.inspect(conn).get_columns(TABLE)} == V1213_COLUMNS
        assert {fk["referred_table"] for fk in sa.inspect(conn).get_foreign_keys(TABLE)} == {"patients", "clinics"}
        assert conn.exec_driver_sql(f"SELECT count(*) FROM {TABLE}").scalar() == 0
        migration.downgrade()  # nothing to rebuild twice

        migration.upgrade()
        assert TABLE not in sa.inspect(conn).get_table_names()


@pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")
def test_postgres_upgrade_drops_the_table_and_its_policies_and_downgrade_restores_the_exact_empty_schema():
    with deploy_role_database("v1214") as db:
        prefix = db.name
        alembic_as_owner(db, "upgrade", BEFORE)
        before = catalog(db.superuser_url, prefix)

        engine = create_engine(db.superuser_url)
        try:
            # Every catalog row of the table and of its OWNED BY sequence (constraint, index and
            # policy names keep the v1208 name "ai_consents_*" after v1213's rename).
            consent_objects = {row for row in before if TABLE in row or "ai_consents_id_seq" in row}
            kinds = {row.split(" ", 1)[0] for row in consent_objects}
            assert {"col", "con", "idx", "pol", "rls", "acl"} <= kinds, sorted(consent_objects)
            assert any(r.startswith("pol ") and "ai_consents_clinic_isolation" in r for r in consent_objects)

            with engine.begin() as connection:
                connection.execute(text("SET LOCAL session_replication_role = replica"))
                connection.execute(text(
                    "INSERT INTO retired_consent_records (patient_id, consent_version, is_withdrawn, "
                    "retired_choices_audit) VALUES (1, '1.0', false, '{\"ai_plan_generation\": true}')"))

            alembic_as_owner(db, "upgrade", REVISION)
            after = catalog(db.superuser_url, prefix)
            assert after == before - consent_objects, (
                sorted(after - (before - consent_objects)), sorted((before - consent_objects) - after))
            with engine.connect() as connection:
                assert connection.execute(text(
                    "SELECT to_regclass('public.retired_consent_records'), to_regclass('public.ai_consents'), "
                    "to_regclass('public.ai_consents_id_seq'), "
                    "(SELECT count(*) FROM pg_policies WHERE tablename IN ('retired_consent_records', 'ai_consents'))"
                )).one() == (None, None, None, 0)

            alembic_as_owner(db, "downgrade", BEFORE)
            restored = catalog(db.superuser_url, prefix)
            assert restored == before, (sorted(restored - before), sorted(before - restored))
            with engine.connect() as connection:
                assert connection.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar() == 0

            alembic_as_owner(db, "upgrade", REVISION)  # back to v1214 itself; later heads (v1215) change other tables
            assert catalog(db.superuser_url, prefix) == after
        finally:
            engine.dispose()
