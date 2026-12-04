"""v1210 on real PostgreSQL: upgrade, downgrade, upgrade, with RLS restored.

Gate claude-release1-full-816c5b5 (2026-10-09) failed at v1210 with
"cannot ALTER TABLE source_permission_grants because it has pending trigger
events": the owner-row inserts queue the deferred current-revision FK check
and re-forcing RLS is an ALTER TABLE. The SQLite tests could not see it (no
RLS, no deferred constraints). This runs the real chain in a throwaway
database (pg_scratch_database), never the shared migrated one.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, pool, text

ROOT = Path(__file__).resolve().parents[2]
OWNER_TABLES = ("source_permission_resources", "source_permission_grants",
                "source_permission_revisions", "source_permission_events")


def alembic(url, *args):
    from sqlalchemy.engine import make_url
    # As the gate's migration step: the API principal is the non-bypass
    # myrehab_app role (only its name is read by the context guard).
    app_url = make_url(url).set(username="myrehab_app", password="unused").render_as_string(hide_password=False)
    env = {**os.environ, "DATABASE_URL": url, "APP_DATABASE_URL": app_url,
           "API_DATABASE_CONTEXT_GUARD": os.environ.get("API_DATABASE_CONTEXT_GUARD", "true")}
    result = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=900)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]


def state(url):
    """Read as the superuser: FORCE RLS hides every permission row from the
    migrator role (it is no admin actor), which is the protection working."""
    from sqlalchemy.engine import make_url
    base = make_url(os.environ["TEST_DATABASE_URL"])
    url = base.set(database=make_url(url).database).render_as_string(hide_password=False)
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        with engine.connect() as c:
            head = c.execute(text("SELECT version_num FROM alembic_version")).scalar()
            owner = c.execute(text(
                "SELECT count(*) FROM source_permission_revisions WHERE authority_basis='owner_decision'"
            )).scalar()
            forced = dict(c.execute(text(
                "SELECT relname, relforcerowsecurity FROM pg_class WHERE relname = ANY(:t)"
            ), {"t": list(OWNER_TABLES)}).all())
            return head, owner, forced
    finally:
        engine.dispose()


@pytest.fixture
def migrator_database():
    """A throwaway database owned by a NOSUPERUSER/NOBYPASSRLS migrator, as the
    gate and staging run alembic (the API context guard refuses a bypass role)."""
    from sqlalchemy.engine import make_url

    PG_TEST_URL = os.environ.get("TEST_DATABASE_URL")

    if not PG_TEST_URL:
        pytest.skip("needs TEST_DATABASE_URL (PostgreSQL)")
    base = make_url(PG_TEST_URL)
    name, role, password = f"{base.database}_v1210_roundtrip"[:63], "v1210_roundtrip_migrator", "roundtrip-pw"
    admin = create_engine(PG_TEST_URL, poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")

    def drop(c):
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        c.execute(text(f'DROP ROLE IF EXISTS "{role}"'))

    with admin.connect() as c:
        drop(c)
        c.execute(text(f"CREATE ROLE \"{role}\" LOGIN PASSWORD '{password}' NOSUPERUSER CREATEDB NOCREATEROLE NOBYPASSRLS"))
        c.execute(text(f'CREATE DATABASE "{name}" OWNER "{role}"'))
    scratch = create_engine(base.set(database=name).render_as_string(hide_password=False),
                            poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")
    with scratch.connect() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        c.execute(text(f'ALTER SCHEMA public OWNER TO "{role}"'))
    scratch.dispose()
    try:
        yield base.set(database=name, username=role, password=password).render_as_string(hide_password=False)
    finally:
        with admin.connect() as c:
            drop(c)
        admin.dispose()


def test_v1210_upgrades_downgrades_and_upgrades_again_with_rls_forced(migrator_database):
    url = migrator_database

    alembic(url, "upgrade", "v1210_owner_approved_sources")
    head, owner, forced = state(url)
    assert head == "v1210_owner_approved_sources" and owner == 12
    assert forced == {t: True for t in OWNER_TABLES}

    alembic(url, "downgrade", "v1208_exercise_media_registrations")
    head, owner, forced = state(url)
    assert head == "v1208_exercise_media_registrations" and owner == 0
    assert forced == {t: True for t in OWNER_TABLES}

    alembic(url, "upgrade", "v1210_owner_approved_sources")
    head, owner, forced = state(url)
    assert head == "v1210_owner_approved_sources" and owner == 12
    assert forced == {t: True for t in OWNER_TABLES}
