"""Execute the shipped bootstrap restriction SQL on an isolated migrated DB.

F-07: the database is a throwaway one migrated to head on the server TEST_DATABASE_URL names
(the one PostgreSQL variable the gate exports). It read SOURCE_PERMISSION_TEST_DATABASE_URL,
which nothing set, so this proof of the append-only permission history never ran.
"""

from pathlib import Path
import re

import pytest
from sqlalchemy import create_engine, text

from tests.migrations.test_schema_drift_gate import _PG_TEST_URL, _throwaway_migrated_db

pytestmark = pytest.mark.skipif(not _PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")

BOOTSTRAP = Path(__file__).resolve().parents[2] / "deploy/hetzner/bootstrap/db-roles.sh"
ROLES = ("myrehab_app", "myrehab_mobile_app")


def bootstrap_block(marker: str) -> str:
    """The DO block that follows `marker` in the shipped db-roles.sh, as psql would run it."""
    body = BOOTSTRAP.read_text().split(marker, 1)[1]
    block = re.search(r"DO \\\$\\\$.*?END \\\$\\\$;", body, re.S)
    assert block is not None, f"Shipped bootstrap must retain the block after {marker!r}"
    return block.group().replace("\\$", "$")


def ensure_deploy_roles(conn) -> None:
    """The deploy's runtime roles, inside the caller's transaction (rolled back with it)."""
    for role in ROLES:
        if not conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
            conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOBYPASSRLS'))


def test_reapplying_bootstrap_preserves_permission_history_and_legacy_grants():
    sql = bootstrap_block("-- Permission authority/history is append-only.")
    tables = (
        "source_permission_resources", "source_permission_grants",
        "source_permission_revisions", "source_permission_events",
        "source_permission_usage", "source_permission_dependencies",
    )
    with _throwaway_migrated_db() as (url, _):
        engine = create_engine(url)
        try:
            with engine.connect() as conn:
                transaction = conn.begin()
                try:
                    assert conn.dialect.name == "postgresql"
                    ensure_deploy_roles(conn)
                    for table in tables:
                        assert conn.execute(text("SELECT to_regclass(:table)"), {"table": "public." + table}).scalar()
                    conn.execute(text(f"GRANT SELECT,INSERT,UPDATE,DELETE ON public.patients TO {','.join(ROLES)}"))
                    before = {
                        role: conn.execute(text("SELECT has_table_privilege(:role,'public.patients','DELETE')"), {"role": role}).scalar()
                        for role in ROLES
                    }
                    for table in tables:
                        conn.execute(text(f"GRANT SELECT,INSERT,UPDATE,DELETE,TRUNCATE ON public.{table} TO {','.join(ROLES)}"))
                    # Execute the actual packaged bootstrap block, not a mirror.
                    conn.execute(text(sql))
                    for role in ROLES:
                        for table in tables:
                            for privilege in ("DELETE", "TRUNCATE", "UPDATE"):
                                allowed = conn.execute(text("SELECT has_table_privilege(:role,:table,:privilege)"), {"role": role, "table": "public." + table, "privilege": privilege}).scalar()
                                assert allowed is (privilege == "UPDATE" and table == "source_permission_grants")
                        assert conn.execute(text("SELECT has_table_privilege(:role,'public.patients','DELETE')"), {"role": role}).scalar() == before[role]
                finally:
                    # Restore every ACL and role, including on assertion/SQL failure.
                    transaction.rollback()
        finally:
            engine.dispose()


def test_the_bootstrap_keeps_audit_logs_append_only_for_the_runtime_roles():
    """F-08: DELETE FROM audit_logs as myrehab_app is refused, after the bootstrap's broad grants.

    The shipped db-roles.sh grants SELECT, INSERT, UPDATE, DELETE on every table to the runtime roles
    and then runs the audit_logs block; this executes exactly that sequence on a migrated database,
    then acts AS each runtime role: insert succeeds, the chainer's hash columns can be stamped,
    DELETE / TRUNCATE / any other UPDATE is refused by PostgreSQL.
    """
    from sqlalchemy.exc import ProgrammingError

    sql = bootstrap_block("-- The security audit trail (audit_logs) is append-only")
    with _throwaway_migrated_db() as (url, _):
        engine = create_engine(url)
        try:
            with engine.connect() as conn:
                transaction = conn.begin()
                try:
                    ensure_deploy_roles(conn)
                    conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {','.join(ROLES)}"))
                    conn.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {','.join(ROLES)}"))
                    conn.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {','.join(ROLES)}"))
                    conn.execute(text(sql))
                    for role in ROLES:
                        conn.execute(text(f"SET LOCAL ROLE {role}"))
                        row_id = conn.execute(text(
                            "INSERT INTO audit_logs (event_type, action, timestamp) "
                            "VALUES ('auth.login', 'login', now()) RETURNING id")).scalar_one()
                        conn.execute(text("UPDATE audit_logs SET prev_hash = :h, record_hash = :h WHERE id = :i"),
                                     {"h": f"{role}-{row_id}".ljust(64, "0")[:64], "i": row_id})
                        for refused in ("DELETE FROM audit_logs WHERE id = :i",
                                        "UPDATE audit_logs SET detail = 'rewritten' WHERE id = :i",
                                        "TRUNCATE audit_logs"):
                            savepoint = conn.begin_nested()
                            with pytest.raises(ProgrammingError, match="permission denied"):
                                conn.execute(text(refused), {"i": row_id})
                            savepoint.rollback()
                        conn.execute(text("RESET ROLE"))
                        assert not conn.execute(text("SELECT has_table_privilege(:r, 'public.audit_logs', 'DELETE')"), {"r": role}).scalar()
                        assert conn.execute(text("SELECT has_table_privilege(:r, 'public.audit_logs', 'INSERT')"), {"r": role}).scalar()
                finally:
                    transaction.rollback()
        finally:
            engine.dispose()
