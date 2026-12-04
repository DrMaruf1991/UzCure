"""Prove mobile-role grants inside one PostgreSQL transaction.

Every role, schema, row, and grant created here is uncommitted and removed by
the final rollback. The test never targets an existing application object.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError


TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    "postgresql" not in TEST_URL,
    reason="mobile runtime-role proof requires PostgreSQL TEST_DATABASE_URL",
)


def test_mobile_runtime_role_has_crud_but_no_ddl_or_rls_bypass() -> None:
    from psycopg2 import errors as pg_errors

    suffix = str(os.getpid())
    role = f"myrehab_mobile_app_test_{suffix}"
    schema = f"mobile_runtime_role_test_{suffix}"
    engine = create_engine(TEST_URL, future=True)

    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            is_superuser = connection.execute(
                text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            ).scalar()
            if not is_superuser:
                pytest.skip("transactional SET ROLE proof requires a superuser test connection")

            connection.execute(
                text(
                    f"CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                    "NOINHERIT NOBYPASSRLS"
                )
            )
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(
                text(
                    f'CREATE TABLE "{schema}".alembic_version '
                    "(version_num VARCHAR(255) PRIMARY KEY)"
                )
            )
            connection.execute(
                text(
                    f'CREATE TABLE "{schema}".mobile_rows '
                    "(id BIGSERIAL PRIMARY KEY, clinic_id INTEGER NOT NULL, value TEXT NOT NULL)"
                )
            )
            connection.execute(
                text(f"INSERT INTO \"{schema}\".alembic_version VALUES ('test_head')")
            )
            connection.execute(
                text(
                    f'INSERT INTO "{schema}".mobile_rows (clinic_id, value) '
                    "VALUES (1, 'one'), (2, 'two')"
                )
            )
            connection.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO {role}'))
            connection.execute(text(f'GRANT SELECT ON "{schema}".alembic_version TO {role}'))
            connection.execute(
                text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{schema}".mobile_rows TO {role}')
            )
            connection.execute(
                text(f'GRANT USAGE, SELECT ON SEQUENCE "{schema}".mobile_rows_id_seq TO {role}')
            )
            connection.execute(
                text(f'ALTER TABLE "{schema}".mobile_rows ENABLE ROW LEVEL SECURITY')
            )
            connection.execute(text(f'ALTER TABLE "{schema}".mobile_rows FORCE ROW LEVEL SECURITY'))
            connection.execute(
                text(
                    f'CREATE POLICY mobile_clinic_scope ON "{schema}".mobile_rows '
                    "FOR ALL USING ("
                    "NULLIF(current_setting('app.clinic_id', true), '') IS NOT NULL "
                    "AND clinic_id = NULLIF(current_setting('app.clinic_id', true), '')::int"
                    ") WITH CHECK ("
                    "NULLIF(current_setting('app.clinic_id', true), '') IS NOT NULL "
                    "AND clinic_id = NULLIF(current_setting('app.clinic_id', true), '')::int)"
                )
            )

            connection.execute(text(f"SET LOCAL ROLE {role}"))
            connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            attributes = connection.execute(
                text(
                    "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, "
                    "rolinherit, rolbypassrls FROM pg_roles WHERE rolname = current_user"
                )
            ).one()
            assert tuple(attributes) == (True, False, False, False, False, False)
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
                == "test_head"
            )

            connection.execute(text("SET LOCAL app.clinic_id = '1'"))
            assert connection.execute(
                text("SELECT clinic_id FROM mobile_rows")
            ).scalars().all() == [1]
            row_id = connection.execute(
                text("INSERT INTO mobile_rows (clinic_id, value) VALUES (1, 'new') RETURNING id")
            ).scalar_one()
            connection.execute(
                text("UPDATE mobile_rows SET value='updated' WHERE id=:id"), {"id": row_id}
            )
            assert (
                connection.execute(
                    text("DELETE FROM mobile_rows WHERE id=:id"), {"id": row_id}
                ).rowcount
                == 1
            )

            denied = (
                "INSERT INTO mobile_rows (clinic_id, value) VALUES (2, 'denied')",
                "CREATE TABLE forbidden_table (id int)",
                "ALTER TABLE mobile_rows ADD COLUMN forbidden int",
                "ALTER TABLE mobile_rows DISABLE ROW LEVEL SECURITY",
                "DROP TABLE mobile_rows",
            )
            for statement in denied:
                with pytest.raises(DBAPIError) as exc_info:
                    with connection.begin_nested():
                        connection.execute(text(statement))
                assert isinstance(exc_info.value.orig, pg_errors.InsufficientPrivilege)

            with pytest.raises(DBAPIError) as exc_info:
                with connection.begin_nested():
                    connection.execute(text("SET LOCAL row_security = off"))
                    connection.execute(text("SELECT * FROM mobile_rows"))
            assert isinstance(exc_info.value.orig, pg_errors.InsufficientPrivilege)
        finally:
            transaction.rollback()
    engine.dispose()
