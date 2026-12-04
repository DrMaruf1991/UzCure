"""Lossless archive-only retirement in both schema directions."""
import importlib.util
import uuid
from pathlib import Path

import sqlalchemy as sa
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_upgrade_and_downgrade_preserve_every_choice_and_generic_consent():
    path = Path(__file__).parents[2] / "alembic/versions/v1213_research_consent_retirement.py"
    spec = importlib.util.spec_from_file_location("retirement", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE patients (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO patients VALUES (7)")
        fields = ", ".join(f"{name} BOOLEAN NOT NULL" for name in migration.AI_FIELDS)
        conn.exec_driver_sql(f"""CREATE TABLE ai_consents (
            id INTEGER PRIMARY KEY, patient_id INTEGER NOT NULL REFERENCES patients(id),
            clinic_id INTEGER, {fields}, data_for_research BOOLEAN NOT NULL,
            consent_version TEXT, consent_text_hash TEXT, ip_address TEXT, user_agent TEXT,
            consented_at DATETIME, updated_at DATETIME, is_withdrawn BOOLEAN,
            withdrawn_at DATETIME, withdrawal_reason TEXT)""")
        conn.exec_driver_sql("CREATE TABLE patient_consent_records (id INTEGER, consent_type TEXT)")
        conn.exec_driver_sql("INSERT INTO patient_consent_records VALUES (1,'AI_PLAN_GENERATION'),(2,'DATA_PROCESSING'),(3,'RESEARCH')")
        for number in range(32):
            bits = [bool(number & (1 << bit)) for bit in range(4)]
            conn.exec_driver_sql("INSERT INTO ai_consents VALUES (?,?,?, ?,?,?,?, ?,?,?,?,?, ?,?,?,?,?)",
                                 (number+1, 7, 9, *bits, bool(number & 16), "original", "hash", "192.0.2.1", "synthetic",
                                  "2020-01-02 03:04:05", None, bool(number%2), None, "reason"))
        before = conn.exec_driver_sql("SELECT * FROM ai_consents ORDER BY id").mappings().all()
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        assert "ai_consents" not in sa.inspect(conn).get_table_names()
        table = sa.Table("retired_consent_records", sa.MetaData(), autoload_with=conn)
        rows = conn.execute(sa.select(table).order_by(table.c.id)).mappings().all()
        assert len(rows) == 32
        # Raw database JSON must not duplicate identifying provenance. Original
        # columns remain authoritative and survive the round trip unchanged.
        raw_audit = conn.exec_driver_sql("SELECT retired_choices_audit FROM retired_consent_records WHERE id=1").scalar_one()
        assert "192.0.2.1" not in raw_audit
        assert "synthetic" not in raw_audit
        assert "withdrawal_reason" not in raw_audit
        for old, row in zip(before, rows):
            assert row["id"] == old["id"] and row["patient_id"] == 7
            assert row["is_withdrawn"] == old["is_withdrawn"]
            assert "data_for_research" not in row
            for key in migration.CHOICE_FIELDS:
                assert row["retired_choices_audit"][key] == bool(old[key])
            assert row["retired_choices_audit"]["consent_text_hash"] == "hash"
            assert row["retired_choices_audit"]["consented_at"] == "2020-01-02T03:04:05"
            for field in ("ip_address", "user_agent", "withdrawal_reason"):
                assert row[field] == old[field]
                assert field not in row["retired_choices_audit"]
        assert sa.inspect(conn).get_foreign_keys("retired_consent_records")[0]["referred_table"] == "patients"
        migration.downgrade()
        after = conn.exec_driver_sql("SELECT * FROM ai_consents ORDER BY id").mappings().all()
        for old, row in zip(before, after):
            for key in old:
                assert row[key] == old[key]
        assert conn.exec_driver_sql("SELECT count(*) FROM patient_consent_records").scalar() == 3


@pytest.mark.integration
def test_postgres_rename_preserves_policy_and_foreign_key_identity(pg_scratch_database):
    path = Path(__file__).parents[2] / "alembic/versions/v1213_research_consent_retirement.py"
    spec = importlib.util.spec_from_file_location("retirement_pg", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine(pg_scratch_database)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE patients (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO patients VALUES (7)")
        fields = ", ".join(f"{name} BOOLEAN NOT NULL DEFAULT false" for name in migration.AI_FIELDS)
        conn.exec_driver_sql(f"""CREATE TABLE ai_consents (
            id INTEGER PRIMARY KEY, patient_id INTEGER NOT NULL REFERENCES patients(id),
            clinic_id INTEGER, {fields}, data_for_research BOOLEAN NOT NULL,
            consent_version TEXT, consent_text_hash TEXT, ip_address TEXT, user_agent TEXT,
            consented_at TIMESTAMPTZ, updated_at TIMESTAMPTZ, is_withdrawn BOOLEAN,
            withdrawn_at TIMESTAMPTZ, withdrawal_reason TEXT)""")
        conn.exec_driver_sql("ALTER TABLE ai_consents ENABLE ROW LEVEL SECURITY")
        conn.exec_driver_sql("ALTER TABLE ai_consents FORCE ROW LEVEL SECURITY")
        conn.exec_driver_sql("CREATE POLICY consent_tenant ON ai_consents USING (false)")
        for number in range(32):
            flags = {name: bool(number & (1 << bit)) for bit, name in enumerate(migration.CHOICE_FIELDS)}
            table = sa.Table("ai_consents", sa.MetaData(), autoload_with=conn)
            conn.execute(table.insert().values(id=number+1, patient_id=7, clinic_id=9,
                **flags, consent_version="original", consent_text_hash="hash",
                ip_address="192.0.2.1", user_agent="synthetic-agent", withdrawal_reason="synthetic reason",
                consented_at="2020-01-02T03:04:05+00:00", is_withdrawn=bool(number%2)))
        before = conn.exec_driver_sql("SELECT * FROM ai_consents ORDER BY id").mappings().all()
        oid = conn.exec_driver_sql("SELECT 'ai_consents'::regclass::oid").scalar()
        fk = conn.exec_driver_sql("SELECT oid FROM pg_constraint WHERE conrelid='ai_consents'::regclass AND contype='f'").scalar()
        role = "retirement_probe_" + uuid.uuid4().hex[:16]
        original_role = conn.exec_driver_sql("SELECT current_user").scalar()
        conn.exec_driver_sql(f'CREATE ROLE "{role}" NOSUPERUSER NOBYPASSRLS')
        conn.exec_driver_sql(f'GRANT USAGE, CREATE ON SCHEMA public TO "{role}"')
        conn.exec_driver_sql(f'ALTER TABLE patients OWNER TO "{role}"')
        conn.exec_driver_sql(f'ALTER TABLE ai_consents OWNER TO "{role}"')
        conn.exec_driver_sql(f'SET LOCAL ROLE "{role}"')
        assert conn.exec_driver_sql("SELECT count(*) FROM ai_consents").scalar() == 0
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        conn.exec_driver_sql("RESET ROLE")
        assert conn.exec_driver_sql("SELECT 'retired_consent_records'::regclass::oid").scalar() == oid
        assert conn.exec_driver_sql("SELECT oid FROM pg_constraint WHERE conrelid='retired_consent_records'::regclass AND contype='f'").scalar() == fk
        assert conn.exec_driver_sql("SELECT count(*) FROM pg_policy WHERE polrelid='retired_consent_records'::regclass AND polname='consent_tenant'").scalar() == 1
        assert conn.exec_driver_sql("SELECT relrowsecurity FROM pg_class WHERE oid='retired_consent_records'::regclass").scalar()
        assert conn.exec_driver_sql("SELECT relforcerowsecurity FROM pg_class WHERE oid='retired_consent_records'::regclass").scalar()
        archive = sa.Table("retired_consent_records", sa.MetaData(), autoload_with=conn)
        assert not set(migration.CHOICE_FIELDS) & set(archive.c.keys())
        rows = conn.execute(sa.select(archive).order_by(archive.c.id)).mappings().all()
        assert len(rows) == 32
        raw_audit = conn.exec_driver_sql("SELECT retired_choices_audit::text FROM retired_consent_records WHERE id=1").scalar_one()
        assert "192.0.2.1" not in raw_audit and "synthetic-agent" not in raw_audit
        assert "withdrawal_reason" not in raw_audit
        for original, row in zip(before, rows):
            assert row["id"] == original["id"] and row["patient_id"] == original["patient_id"]
            for key in migration.CHOICE_FIELDS:
                assert row["retired_choices_audit"][key] == original[key]
            assert row["consented_at"] == original["consented_at"]
            for key in ("ip_address", "user_agent", "withdrawal_reason"):
                assert row[key] == original[key]
                assert key not in row["retired_choices_audit"]
        conn.exec_driver_sql(f'SET LOCAL ROLE "{role}"')
        migration.downgrade()
        conn.exec_driver_sql("RESET ROLE")
        after = conn.exec_driver_sql("SELECT * FROM ai_consents ORDER BY id").mappings().all()
        assert after == before
        conn.exec_driver_sql(f'SET LOCAL ROLE "{role}"')
        migration.upgrade()
        conn.exec_driver_sql("RESET ROLE")
        assert conn.exec_driver_sql("SELECT count(*) FROM retired_consent_records").scalar() == 32
        reupgraded = conn.execute(sa.select(archive).order_by(archive.c.id)).mappings().all()
        assert reupgraded == rows
        conn.exec_driver_sql(f'REASSIGN OWNED BY "{role}" TO "{original_role}"')
        conn.exec_driver_sql(f'DROP OWNED BY "{role}"')
        conn.exec_driver_sql(f'DROP ROLE "{role}"')
    engine.dispose()


def _retired_sqlite_database():
    path = Path(__file__).parents[2] / "alembic/versions/v1213_research_consent_retirement.py"
    spec = importlib.util.spec_from_file_location("retirement_guard", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    conn = engine.connect()
    conn.exec_driver_sql("CREATE TABLE patients (id INTEGER PRIMARY KEY)")
    conn.exec_driver_sql("INSERT INTO patients VALUES (7)")
    fields = ", ".join(f"{name} BOOLEAN NOT NULL" for name in migration.AI_FIELDS)
    conn.exec_driver_sql(f"""CREATE TABLE ai_consents (
        id INTEGER PRIMARY KEY, patient_id INTEGER NOT NULL REFERENCES patients(id),
        clinic_id INTEGER, {fields}, data_for_research BOOLEAN NOT NULL,
        consent_version TEXT, consent_text_hash TEXT, ip_address TEXT, user_agent TEXT,
        consented_at DATETIME, updated_at DATETIME, is_withdrawn BOOLEAN,
        withdrawn_at DATETIME, withdrawal_reason TEXT)""")
    conn.exec_driver_sql("INSERT INTO ai_consents VALUES (1,7,9, 1,0,1,0, 1,'v1','hash','192.0.2.1','synthetic',"
                         "'2020-01-02 03:04:05',NULL,0,NULL,NULL)")
    migration.op = Operations(MigrationContext.configure(conn))
    migration.upgrade()
    return migration, conn


@pytest.mark.parametrize("change", [
    "UPDATE retired_consent_records SET is_withdrawn = 1, withdrawn_at = '2026-10-09 10:00:00'",
    "UPDATE retired_consent_records SET consent_version = 'v2'",
    "UPDATE retired_consent_records SET consented_at = '2021-01-01 00:00:00'",
], ids=["withdrawn-after-retirement", "version-changed", "consent-time-changed"])
def test_a_downgrade_refuses_to_drop_a_snapshot_its_columns_no_longer_hold(change):
    """R3 for v1213: a retirement snapshot whose audit fields differ from the row's
    columns is the only record of the state at retirement; the downgrade refuses
    instead of dropping it, and the archive stays as it was."""
    migration, conn = _retired_sqlite_database()
    conn.exec_driver_sql(change)
    with pytest.raises(RuntimeError, match="Retired consent snapshots must be preserved"):
        migration.downgrade()
    assert "retired_consent_records" in sa.inspect(conn).get_table_names()
    assert conn.exec_driver_sql("SELECT retired_choices_audit FROM retired_consent_records").scalar() is not None
    conn.close()


def test_a_snapshot_its_columns_still_hold_downgrades_and_restores_the_choices():
    migration, conn = _retired_sqlite_database()
    migration.downgrade()
    row = conn.exec_driver_sql("SELECT * FROM ai_consents").mappings().one()
    assert [row[name] for name in migration.CHOICE_FIELDS] == [1, 0, 1, 0, 1]
    assert row["consent_version"] == "v1"
    conn.close()
