"""v1219 folds each generation job's historical notices into its one notice (ROOT-LEDGER S3).

The staging shape (staging-probes/S3-engine/before.txt): every job has plan_pending_approval/high
under `job:<id>` and plan_requires_review/critical under `job:<id>:safety_gate`, both unresolved;
job 61560468 is a technical stop announced "plan ready". After the revision: one unresolved row
per (recipient, job) keyed `job:<id>`, a technical stop's row is plan_generation_failed with no
acknowledgement clock, an incomplete draft never reads "plan ready"; a second run changes nothing.
SQLite through alembic's operations, and the real chain on PostgreSQL (TEST_DATABASE_URL).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

from tests.migrations._deploy_role_database import PG_TEST_URL, alembic_as_owner, deploy_role_database

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1219_one_notice_per_generation_job.py"

JOBS = {"stop": "stopped_technical", "draft": "draft_incomplete", "done": "completed_four_language"}


def _migration():
    spec = importlib.util.spec_from_file_location("v1219", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _seed_notices(conn, *, true="1", false="0"):
    nid = 0
    for job in JOBS:
        for kind, priority, key, template in (
            ("plan_pending_approval", "high", f"job:{job}", "plan_pending_ai_approval"),
            ("plan_requires_review", "critical", f"job:{job}:safety_gate", "plan_requires_review"),
        ):
            nid += 1
            conn.execute(text(
                "INSERT INTO notifications (id, user_id, title, body, template_key, notification_type, priority, "
                f"dedup_key, is_resolved, escalation_deadline_at) VALUES (:i, 1, 'Rehabilitation plan ready for review', "
                f"'b', :t, :n, :p, :k, {false}, CASE WHEN :p = 'critical' THEN CURRENT_TIMESTAMP END)"),
                {"i": nid, "t": template, "n": kind, "p": priority, "k": key})
    # Another job's notice that is already single, and an unrelated notice.
    conn.execute(text("INSERT INTO notifications (id, user_id, title, body, template_key, notification_type, "
                      f"priority, dedup_key, is_resolved) VALUES (100, 1, 't', 'b', 'x', 'patient_alert', 'critical', "
                      f"'alert:1', {false})"))


def _state(conn):
    return sorted(tuple(r) for r in conn.execute(text(
        "SELECT dedup_key, notification_type, template_key, escalation_deadline_at IS NOT NULL FROM notifications "
        "WHERE is_resolved = :f AND notification_type LIKE 'plan_%' ORDER BY id"), {"f": False}).fetchall())


EXPECTED = sorted([
    ("job:stop", "plan_generation_failed", "plan_generation_failed", False),
    ("job:draft", "plan_requires_review", "plan_requires_review", True),
    ("job:done", "plan_requires_review", "plan_requires_review", True),
])


def test_sqlite_fold_is_one_unresolved_notice_per_job_and_idempotent():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE plan_generation_jobs (id VARCHAR(36) PRIMARY KEY, outcome VARCHAR(32))"))
        conn.execute(text(
            "CREATE TABLE notifications (id INTEGER PRIMARY KEY, user_id INTEGER, title VARCHAR(200), body TEXT, "
            "template_key VARCHAR(80), notification_type VARCHAR(50), priority VARCHAR(20), dedup_key VARCHAR(160), "
            "is_resolved BOOLEAN NOT NULL, resolved_at DATETIME, escalation_deadline_at DATETIME)"))
        for job, outcome in JOBS.items():
            conn.execute(text("INSERT INTO plan_generation_jobs VALUES (:i, :o)"), {"i": job, "o": outcome})
        _seed_notices(conn)
        migration = _migration()
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        assert _state(conn) == EXPECTED
        assert conn.execute(text("SELECT count(*) FROM notifications WHERE is_resolved = 1")).scalar() == 3
        assert conn.execute(text("SELECT is_resolved FROM notifications WHERE id = 100")).scalar() == 0
        migration.upgrade()
        assert _state(conn) == EXPECTED


def test_sqlite_an_incomplete_draft_never_keeps_plan_ready():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE plan_generation_jobs (id VARCHAR(36) PRIMARY KEY, outcome VARCHAR(32))"))
        conn.execute(text(
            "CREATE TABLE notifications (id INTEGER PRIMARY KEY, user_id INTEGER, title VARCHAR(200), body TEXT, "
            "template_key VARCHAR(80), notification_type VARCHAR(50), priority VARCHAR(20), dedup_key VARCHAR(160), "
            "is_resolved BOOLEAN NOT NULL, resolved_at DATETIME, escalation_deadline_at DATETIME)"))
        conn.execute(text("INSERT INTO plan_generation_jobs VALUES ('d', 'draft_incomplete')"))
        conn.execute(text("INSERT INTO notifications VALUES (1, 1, 'Rehabilitation plan ready for review', 'b', "
                          "'plan_pending_ai_approval', 'plan_pending_approval', 'high', 'job:d', 0, NULL, NULL)"))
        migration = _migration()
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        row = conn.execute(text("SELECT template_key, title FROM notifications WHERE id = 1")).one()
        assert row == ("plan_draft_incomplete", "Rehabilitation draft needs completion")


@pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")
def test_postgres_fold_on_the_real_chain_from_v1218():
    with deploy_role_database("v1219") as db:
        alembic_as_owner(db, "upgrade", "v1218_plan_job_terminal_outcome")
        su = create_engine(db.superuser_url)
        try:
            from tests._reference_rows import seed

            with su.begin() as conn:
                seed(conn, users=[1])
                conn.execute(text("SET session_replication_role = replica"))
                for job, outcome in JOBS.items():
                    conn.execute(text(
                        "INSERT INTO plan_generation_jobs (id, doctor_id, clinic_id, request_payload, request_hash, "
                        "status, outcome, attempt_count, edit_count) VALUES (:i, 1, 1, '\\x00', :i, 'succeeded', :o, 0, 0)"),
                        {"i": job, "o": outcome})
                _seed_notices(conn, true="true", false="false")
            alembic_as_owner(db, "upgrade", "head")
            with su.connect() as conn:
                assert _state(conn) == EXPECTED
        finally:
            su.dispose()
