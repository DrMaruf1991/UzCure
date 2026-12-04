"""v1215 (F-08): DELETE FROM audit_logs as the API's runtime role is refused by PostgreSQL.

Built with the deploy's role model (_deploy_role_database: owner runs alembic, the runtime roles get
the owner's default privileges) and migrated as the owner, exactly as start.sh does. Before v1215 the
runtime role could DELETE and UPDATE audit_logs; at head it can INSERT and stamp the chainer's two
hash columns, nothing else; a downgrade gives the default privileges back, an upgrade removes them.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from tests.migrations._deploy_role_database import PG_TEST_URL, alembic_as_owner, deploy_role_database

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")


def _act_as_runtime_role(app_url: str) -> dict[str, str]:
    """What the API's runtime role may do to audit_logs, statement by statement."""
    outcome: dict[str, str] = {}
    engine = create_engine(app_url)
    try:
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                row = conn.execute(text(
                    "INSERT INTO audit_logs (event_type, action, timestamp) "
                    "VALUES ('auth.login', 'login', now()) RETURNING id")).scalar_one()
                outcome["insert"] = "allowed"
                for name, sql in (
                    ("stamp_chain", "UPDATE audit_logs SET prev_hash = repeat('a', 64), record_hash = repeat('b', 64) WHERE id = :i"),
                    ("rewrite", "UPDATE audit_logs SET detail = 'rewritten' WHERE id = :i"),
                    ("delete", "DELETE FROM audit_logs WHERE id = :i"),
                    ("truncate", "TRUNCATE audit_logs"),
                ):
                    savepoint = conn.begin_nested()
                    try:
                        conn.execute(text(sql), {"i": row})
                        outcome[name] = "allowed"
                    except ProgrammingError as exc:
                        assert "permission denied" in str(exc), exc
                        outcome[name] = "refused"
                    finally:
                        savepoint.rollback()
            finally:
                tx.rollback()
    finally:
        engine.dispose()
    return outcome


def test_the_runtime_role_can_append_but_never_delete_or_rewrite_the_audit_trail():
    with deploy_role_database("f08v1215") as db:
        alembic_as_owner(db, "upgrade", "v1214_drop_ai_consent_table")
        assert _act_as_runtime_role(db.app_url) == {
            "insert": "allowed", "stamp_chain": "allowed", "rewrite": "allowed",
            "delete": "allowed", "truncate": "refused",
        }, "the hole v1215 closes is no longer reproduced: re-check the baseline"

        alembic_as_owner(db, "upgrade", "head")
        assert _act_as_runtime_role(db.app_url) == {
            "insert": "allowed", "stamp_chain": "allowed", "rewrite": "refused",
            "delete": "refused", "truncate": "refused",
        }

        alembic_as_owner(db, "downgrade", "v1214_drop_ai_consent_table")
        assert _act_as_runtime_role(db.app_url)["delete"] == "allowed"
        alembic_as_owner(db, "upgrade", "head")
        assert _act_as_runtime_role(db.app_url)["delete"] == "refused"
