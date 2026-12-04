"""DD-9 (v1100) on PostgreSQL: an INVALID index left by a failed concurrent build is repaired.

The offline half (tests/migrations/test_no_concurrent_index_ddl_inside_a_function.py) drives
v1100 with a recording connection. This builds the real failure: duplicate current plans make
`CREATE UNIQUE INDEX CONCURRENTLY` fail, which leaves the index INVALID; the duplicates are
then cleaned, and `alembic upgrade v1100` as the migration role must drop the invalid build
(top-level DROP INDEX CONCURRENTLY), rebuild it and find it valid. At 65b73a6 the DROP ran
inside a DO block and PostgreSQL refused it ("cannot be executed from a function").
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from tests.migrations._deploy_role_database import (
    PG_TEST_URL,
    alembic_as_owner,
    deploy_role_database,
)

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")

INDEX = "uq_rehab_plans_one_current_per_patient_clinic"


def _validity(url: str):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return conn.execute(text(
                "SELECT i.indisvalid FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid "
                "WHERE c.relname = :n"), {"n": INDEX}).scalar()
    finally:
        engine.dispose()


def test_v1100_rebuilds_an_invalid_index_on_postgresql():
    with deploy_role_database("o47v1100") as db:
        alembic_as_owner(db, "upgrade", "v1099_plan_generation_calls")
        engine = create_engine(db.superuser_url, isolation_level="AUTOCOMMIT")
        try:
            with engine.connect() as conn:
                conn.execute(text(f"DROP INDEX {INDEX}"))
                conn.execute(text("SET session_replication_role = replica"))
                conn.execute(text(
                    "INSERT INTO rehab_plans (id, version_number, patient_id, clinic_id, diagnosis, "
                    "diagnosis_hash, is_current_version) VALUES "
                    "(7101, 1, 71, 7, 'x', 'h', true), (7102, 2, 71, 7, 'x', 'h', true)"))
                with pytest.raises(Exception):
                    conn.execute(text(
                        f"CREATE UNIQUE INDEX CONCURRENTLY {INDEX} ON rehab_plans (patient_id, clinic_id) "
                        "WHERE is_current_version = TRUE"))
                conn.execute(text("UPDATE rehab_plans SET is_current_version = false WHERE id = 7101"))
        finally:
            engine.dispose()
        assert _validity(db.superuser_url) is False, "the failed build must leave an INVALID index"

        alembic_as_owner(db, "upgrade", "v1100_assert_current_plan_index_valid")
        assert _validity(db.superuser_url) is True
