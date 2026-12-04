"""Exercise real clinic RLS as a non-owner role in an isolated local PG schema."""
from __future__ import annotations

import os
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from app.db import rls

TABLES = (
    "plan_activation_receipts", "plan_generation_media",
    "plan_generation_request_receipts", "plan_media_imports",
)
URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif("postgresql" not in URL, reason="Requires local PostgreSQL")


@pytest.fixture(scope="module", params=[False, True], ids=["permissive", "strict"])
def pg_scope(request):
    parsed = make_url(URL)
    assert parsed.host in {"localhost", "127.0.0.1"}, "This mutating probe is local-only"
    suffix = uuid.uuid4().hex[:10]
    schema = f"rehab_rls_{suffix}"
    role = f"rehab_rls_role_{suffix}"
    password = uuid.uuid4().hex
    admin = create_engine(URL, isolation_level="AUTOCOMMIT")
    patch = pytest.MonkeyPatch()
    patch.setattr(rls, "strict_rls_enabled", lambda: request.param)
    with admin.connect() as connection:
        connection.execute(text(f"CREATE ROLE {role} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}'"))
        connection.execute(text(f"CREATE SCHEMA {schema}"))
        connection.execute(text(f"SET search_path TO {schema}"))
        for table in TABLES:
            # Exact production names and isolation column, isolated from clinical
            # fixtures. Approval/media content validation has separate HTTP tests.
            connection.execute(text(f"CREATE TABLE {table} (id int PRIMARY KEY, clinic_id int NOT NULL, value text)"))
            connection.execute(text(f"INSERT INTO {table} VALUES (1,1,'clinic-one'),(2,2,'clinic-two')"))
            connection.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {role}"))
        connection.execute(text(f"GRANT USAGE ON SCHEMA {schema} TO {role}"))
        rls.apply_rls_policies(connection)
    app = create_engine(parsed.set(username=role, password=password))
    with app.connect() as connection:
        assert connection.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user")).scalar() is False
    try:
        yield admin, app, schema, request.param
    finally:
        app.dispose()
        with admin.connect() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
            connection.execute(text(f"DROP OWNED BY {role}"))
            connection.execute(text(f"DROP ROLE {role}"))
        admin.dispose()
        patch.undo()


def prepare(connection, schema, clinic=None):
    connection.execute(text(f"SET LOCAL search_path TO {schema}"))
    connection.execute(text("SELECT set_config('app.bypass_rls', '', true)"))
    connection.execute(text("SELECT set_config('app.clinic_id', :clinic, true)"), {"clinic": "" if clinic is None else str(clinic)})


@pytest.mark.parametrize("table", TABLES)
def test_unfiltered_reads_cannot_cross_clinic(pg_scope, table):
    _, app, schema, _ = pg_scope
    with app.begin() as connection:
        prepare(connection, schema, 1)
        assert connection.execute(text(f"SELECT id FROM {table} ORDER BY id")).scalars().all() == [1]
        prepare(connection, schema, 2)
        assert connection.execute(text(f"SELECT id FROM {table} ORDER BY id")).scalars().all() == [2]


@pytest.mark.parametrize("table", TABLES)
def test_foreign_insert_rejected_by_database(pg_scope, table):
    _, app, schema, _ = pg_scope
    with app.connect() as connection:
        transaction = connection.begin()
        try:
            prepare(connection, schema, 1)
            with pytest.raises(DBAPIError) as failure:
                connection.execute(text(f"INSERT INTO {table} VALUES (100,2,'forbidden')"))
        finally:
            transaction.rollback()
        assert failure.value.orig.pgcode == "42501"


@pytest.mark.parametrize("table", TABLES)
def test_foreign_update_and_delete_cannot_touch_row(pg_scope, table):
    _, app, schema, _ = pg_scope
    with app.connect() as connection:
        transaction = connection.begin()
        prepare(connection, schema, 1)
        assert connection.execute(text(f"UPDATE {table} SET value='forbidden' WHERE id=2")).rowcount == 0
        assert connection.execute(text(f"DELETE FROM {table} WHERE id=2")).rowcount == 0
        transaction.rollback()


@pytest.mark.parametrize("table", TABLES)
def test_authorized_crud_and_clinic_rewrite_guard(pg_scope, table):
    _, app, schema, _ = pg_scope
    with app.connect() as connection:
        transaction = connection.begin()
        prepare(connection, schema, 1)
        assert connection.execute(text(f"INSERT INTO {table} VALUES (100,1,'authorized')")).rowcount == 1
        assert connection.execute(text(f"UPDATE {table} SET value='changed' WHERE id=100")).rowcount == 1
        assert connection.execute(text(f"DELETE FROM {table} WHERE id=100")).rowcount == 1
        transaction.rollback()
        transaction = connection.begin()
        try:
            prepare(connection, schema, 1)
            with pytest.raises(DBAPIError) as failure:
                connection.execute(text(f"UPDATE {table} SET clinic_id=2 WHERE id=1"))
        finally:
            transaction.rollback()
        assert failure.value.orig.pgcode == "42501"


@pytest.mark.parametrize("table", TABLES)
def test_existing_strict_and_trusted_worker_contract(pg_scope, table):
    _, app, schema, strict = pg_scope
    with app.begin() as connection:
        prepare(connection, schema)
        assert connection.execute(text(f"SELECT count(*) FROM {table}")).scalar() == (0 if strict else 2)
        connection.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
        assert connection.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 2


def test_policy_reapplication_and_force_are_idempotent(pg_scope):
    admin, _, schema, _ = pg_scope
    with admin.connect() as connection:
        connection.execute(text(f"SET search_path TO {schema}"))
        assert set(rls.apply_rls_policies(connection)) == set(TABLES)
        rows = connection.execute(text("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class JOIN pg_namespace ON pg_namespace.oid=relnamespace WHERE nspname=:schema AND relkind='r'"), {"schema": schema}).all()
        assert {row[0] for row in rows} == set(TABLES)
        assert all(row[1] and row[2] for row in rows)


def test_actual_migration_roundtrip_preserves_rows_and_unrelated_policy(pg_scope, monkeypatch):
    admin, app, schema, _ = pg_scope
    path = Path(__file__).resolve().parents[2] / "alembic/versions/v1112_rehab_workflow_rls.py"
    spec = importlib.util.spec_from_file_location("rehab_workflow_rls_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with admin.connect() as connection:
        connection.execute(text(f"SET search_path TO {schema}"))
        connection.execute(text("CREATE TABLE unrelated_scope (id int, clinic_id int)"))
        for statement in rls._policy_sql("unrelated_scope"):
            connection.execute(text(statement))
        monkeypatch.setattr(migration, "op", SimpleNamespace(get_bind=lambda: connection))
        migration.downgrade()
        for table in TABLES:
            assert connection.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 2
        assert connection.execute(text("SELECT count(*) FROM pg_policies WHERE schemaname=:schema"), {"schema": schema}).scalar() == 1
        migration.upgrade()
        migration.upgrade()
        assert connection.execute(text("SELECT count(*) FROM pg_policies WHERE schemaname=:schema"), {"schema": schema}).scalar() == 5
    with app.begin() as connection:
        prepare(connection, schema, 2)
        for table in TABLES:
            assert connection.execute(text(f"SELECT id FROM {table}")).scalars().all() == [2]
