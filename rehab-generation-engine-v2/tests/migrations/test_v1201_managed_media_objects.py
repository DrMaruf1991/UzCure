"""New private native metadata foundation; no usable playback or rights grants."""

import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError

from app.core.managed_media_storage import CHUNK_BYTES, NativeMediaDescriptor
from app.models.managed_media_object import ManagedMediaObject
from tests.migrations.test_case_source_permissions_pg import (
    case_pg as case_pg_fixture, pg as pg_fixture, ordinary_owner,
)
from tests.migrations.test_v1197_source_permissions import identity, proposal

case_pg = case_pg_fixture
pg = pg_fixture


def migration():
    path = Path(__file__).resolve().parents[2] / "alembic/versions/v1201_managed_media_objects.py"
    spec = importlib.util.spec_from_file_location("native_object_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_native_migration_sqlite_additive_empty_roundtrip():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        for statement in ("CREATE TABLE clinics(id INTEGER PRIMARY KEY)",
                          "CREATE TABLE users(id INTEGER PRIMARY KEY)",
                          "CREATE TABLE source_permission_resources(id VARCHAR(36) PRIMARY KEY)"):
            conn.execute(text(statement))
        with Operations.context(MigrationContext.configure(conn)):
            migration().upgrade()
            assert "managed_media_objects" in inspect(conn).get_table_names()
            assert conn.execute(text("SELECT count(*) FROM managed_media_objects")).scalar_one() == 0
            migration().downgrade()
            assert set(inspect(conn).get_table_names()) == {"clinics", "users", "source_permission_resources"}
    engine.dispose()


@pytest.fixture
def native_pg(pg):
    # The migration under test starts from source-permission parents only.
    # Modern clinical-media ORM prerequisites must not pre-create this table.
    _, schema, role, session = pg
    with session(runtime=False) as (db, _):
        with Operations.context(MigrationContext.configure(db.connection())):
            migration().upgrade()
        db.execute(text(f"GRANT SELECT,INSERT,UPDATE,DELETE,TRUNCATE ON managed_media_objects TO {role}"))
    return pg


def metadata(resource):
    identity = uuid4()
    descriptor = NativeMediaDescriptor(str(identity), f"objects/{identity.hex}/{'b'*64}.bin",
                                       "b"*64, 1, "video/mp4", CHUNK_BYTES, ("d"*64,))
    return ManagedMediaObject.from_descriptor(descriptor, resource, created_by=1)


def synthetic_resource(session):
    with identity(1), session() as (_, repo):
        return repo.create_resource(proposal("resource").scope, public=True)


def test_pg_default_deny_even_admin_and_broad_grants(native_pg):
    _, _, _, session = native_pg
    resource = synthetic_resource(session)
    with session(runtime=False) as (db, _):
        db.add(metadata(resource))  # Explicit isolated maintenance fixture, not a rights admission.
    with identity(1), session() as (db, repo):
        repo._admin()
        assert db.query(ManagedMediaObject).count() == 0
        with pytest.raises(DBAPIError):
            with db.begin_nested():
                db.add(metadata(resource))
                db.flush()


@pytest.mark.parametrize("mutation", [
    "UPDATE managed_media_objects SET content_sha256=repeat('e',64)",
    "DELETE FROM managed_media_objects",
    "TRUNCATE managed_media_objects",
])
def test_pg_native_identity_is_immutable_even_to_maintenance_writer(native_pg, mutation):
    _, _, _, session = native_pg
    resource = synthetic_resource(session)
    with session(runtime=False) as (db, _):
        row = metadata(resource)
        db.add(row)
        db.flush()
        with pytest.raises(DBAPIError):
            with db.begin_nested():
                db.execute(text(mutation))
        assert db.query(ManagedMediaObject).count() == 1
        assert db.query(ManagedMediaObject).one().content_sha256 == "b"*64


@pytest.mark.parametrize("field,value", [
    ("resource_version", "forged"), ("source_uri_sha256", "f"*64),
    ("content_sha256", "f"*64), ("scope_key", "clinic:1"),
    ("storage_key", "../escape"), ("chunk_sha256", ["not-a-hash"]),
    ("chunk_sha256", [None]), ("chunk_sha256", [int("1"*64)]),
])
def test_pg_native_insert_cannot_relabel_resource_or_storage_identity(native_pg, field, value):
    _, _, _, session = native_pg
    resource = synthetic_resource(session)
    with session(runtime=False) as (db, _):
        row = metadata(resource)
        setattr(row, field, value)
        with pytest.raises(DBAPIError):
            with db.begin_nested():
                db.add(row)
                db.flush()
        assert db.query(ManagedMediaObject).count() == 0


def test_pg_populated_downgrade_refuses_hidden_history_and_preserves_force(native_pg):
    _, schema, _, session = native_pg
    resource = synthetic_resource(session)
    with session(runtime=False) as (db, _):
        db.add(metadata(resource))
        db.flush()
        ordinary_owner(db, schema)
        owner = db.execute(text("SELECT current_user")).scalar_one()
        db.execute(text("RESET ROLE"))
        db.execute(text(f"ALTER TABLE managed_media_objects OWNER TO {owner}"))
        db.execute(text(f"SET LOCAL ROLE {owner}"))
        assert db.query(ManagedMediaObject).count() == 0
        with pytest.raises(RuntimeError, match="preserv"):
            with db.begin_nested():
                with Operations.context(MigrationContext.configure(db.connection())):
                    migration().downgrade()
        assert db.execute(text("SELECT relforcerowsecurity FROM pg_class "
                               "WHERE oid='managed_media_objects'::regclass")).scalar_one()
        db.execute(text("RESET ROLE"))
        assert db.query(ManagedMediaObject).count() == 1
