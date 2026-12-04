"""A throwaway PostgreSQL database with the deploy's role model, and alembic run as its owner.

deploy/hetzner/bootstrap/db-roles.sh (host repository) is the role model this mirrors:

  owner   LOGIN NOSUPERUSER CREATEDB NOCREATEROLE NOBYPASSRLS   owns the schema; runs alembic
  app     LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS   the API (APP_DATABASE_URL)
  mobile  the same grants as app

The superuser creates the database (owned by owner), the vector and pg_stat_statements
extensions, hands the public schema to owner and revokes CREATE from PUBLIC. Every
migration then runs as owner, exactly as the API container does at boot (start.sh).

Only TEST_DATABASE_URL's server is used; every database and role made here is
dropped again.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

PG_TEST_URL = os.environ.get("TEST_DATABASE_URL")
BACKEND_DIR = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class DeployDatabase:
    name: str
    owner_url: str
    app_url: str
    superuser_url: str
    app_role: str


def _url(role: str | None, password: str | None, database: str) -> str:
    parsed = make_url(PG_TEST_URL)
    if role is not None:
        parsed = parsed.set(username=role, password=password)
    return parsed.set(database=database).render_as_string(hide_password=False)


@contextmanager
def deploy_role_database(prefix: str = "o47"):
    name = f"{prefix}_{uuid.uuid4().hex[:10]}_test"
    owner, app, mobile = f"{name}_owner", f"{name}_app", f"{name}_mobile"
    admin = create_engine(_url(None, None, "postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(
                f'CREATE ROLE "{owner}" LOGIN NOSUPERUSER CREATEDB NOCREATEROLE NOBYPASSRLS '
                "PASSWORD 'pw'"))
            for role in (app, mobile):
                conn.execute(text(
                    f'CREATE ROLE "{role}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT '
                    "NOBYPASSRLS PASSWORD 'pw'"))
            conn.execute(text(f'CREATE DATABASE "{name}" OWNER "{owner}"'))
        su = create_engine(_url(None, None, name), isolation_level="AUTOCOMMIT")
        try:
            with su.connect() as conn:
                for statement in (
                    "CREATE EXTENSION IF NOT EXISTS vector",
                    "CREATE EXTENSION IF NOT EXISTS pg_stat_statements",
                    f'ALTER SCHEMA public OWNER TO "{owner}"',
                    "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
                    f'GRANT CONNECT ON DATABASE "{name}" TO "{app}", "{mobile}"',
                    f'GRANT USAGE ON SCHEMA public TO "{app}", "{mobile}"',
                    f'ALTER DEFAULT PRIVILEGES FOR ROLE "{owner}" IN SCHEMA public '
                    f'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "{app}", "{mobile}"',
                    f'ALTER DEFAULT PRIVILEGES FOR ROLE "{owner}" IN SCHEMA public '
                    f'GRANT USAGE, SELECT ON SEQUENCES TO "{app}", "{mobile}"',
                ):
                    conn.execute(text(statement))
        finally:
            su.dispose()
        yield DeployDatabase(
            name=name,
            owner_url=_url(owner, "pw", name),
            app_url=_url(app, "pw", name),
            superuser_url=_url(None, None, name),
            app_role=app,
        )
    finally:
        with admin.connect() as conn:
            conn.execute(text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = :d AND pid <> pg_backend_pid()"), {"d": name})
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
            for role in (owner, app, mobile):
                conn.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        admin.dispose()


def alembic_as_owner(db: DeployDatabase, *args: str, trace: bool = False,
                     check: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(
        DATABASE_URL=db.owner_url,
        APP_DATABASE_URL=db.app_url,
        API_DATABASE_CONTEXT_GUARD="true",
        PYTHONIOENCODING="utf-8",
    )
    env.pop("TEST_DATABASE_URL", None)
    if trace:
        env["ALEMBIC_SCHEMA_TRACE"] = "1"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=BACKEND_DIR, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
    )
    if check:
        assert result.returncode == 0, (
            f"alembic {' '.join(args)} as the migration role failed:\n"
            f"{result.stdout[-4000:]}\n{result.stderr[-6000:]}"
        )
    return result


def schema_traces(output: str) -> list[tuple[str, set[str]]]:
    out = []
    for line in output.splitlines():
        if line.startswith("SCHEMA_TRACE "):
            _, revision, objects = line.split(" ", 2)
            out.append((revision, set(objects.split("|"))))
    return out


CATALOG_SQL = """
SELECT 'col ' || c.relname || '.' || a.attname || ' ' || format_type(a.atttypid, a.atttypmod)
       || CASE WHEN a.attnotnull THEN ' NOT NULL' ELSE '' END
       || COALESCE(' DEFAULT ' || pg_get_expr(d.adbin, d.adrelid), '')
  FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
  LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
 WHERE n.nspname IN ('public', 'generation_operations') AND c.relkind IN ('r', 'p')
   AND a.attnum > 0 AND NOT a.attisdropped
UNION ALL
SELECT 'con ' || conrelid::regclass || ' ' || conname || ' ' || pg_get_constraintdef(oid)
  FROM pg_constraint WHERE connamespace IN ('public'::regnamespace)
UNION ALL
SELECT 'idx ' || indexdef FROM pg_indexes WHERE schemaname IN ('public', 'generation_operations')
UNION ALL
SELECT 'pol ' || tablename || ' ' || policyname || ' ' || permissive || ' '
       || array_to_string(roles, ',') || ' ' || cmd || ' ' || COALESCE(qual, '') || ' '
       || COALESCE(with_check, '')
  FROM pg_policies WHERE schemaname = 'public'
UNION ALL
SELECT 'rls ' || relname || ' ' || relrowsecurity || ' ' || relforcerowsecurity
  FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
UNION ALL
SELECT 'fn ' || pg_get_functiondef(p.oid)
  FROM pg_proc p
 WHERE p.pronamespace IN ('public'::regnamespace) AND p.prokind = 'f'
   AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
UNION ALL
SELECT 'trg ' || pg_get_triggerdef(t.oid) FROM pg_trigger t
  JOIN pg_class c ON c.oid = t.tgrelid
 WHERE c.relnamespace = 'public'::regnamespace AND NOT t.tgisinternal
UNION ALL
SELECT 'acl ' || relname || ' ' || COALESCE(relacl::text, '')
  FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'S')
"""


def catalog(url: str, role_prefix: str) -> set[str]:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(CATALOG_SQL)).scalars().all()
    finally:
        engine.dispose()
    return {row.replace(role_prefix, "<db>") for row in rows}
