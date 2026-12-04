"""Data-preservation proof for the v1048 session-lineage migration."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
from sqlalchemy import create_engine, text

_PG_TEST_URL = os.environ.get("TEST_DATABASE_URL")
_BACKEND_DIR = Path(__file__).resolve().parents[2]


def _with_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", parts.query, parts.fragment))


def _alembic(db_url: str, *args: str) -> None:
    env = dict(os.environ)
    env["DATABASE_URL"] = db_url
    env["TEST_DATABASE_URL"] = db_url
    # The deployed split-role contract (v1145): migrations run as the admin
    # URL and APP_DATABASE_URL names a separate non-bypass API role, created
    # per throwaway database below. Inheriting the superuser test URL as the
    # API role made v1145 refuse: "requires a non-bypass database role".
    from sqlalchemy.engine import make_url

    parsed = make_url(db_url)
    env["APP_DATABASE_URL"] = parsed.set(
        username=f"{parsed.database}_api", password="unused"
    ).render_as_string(hide_password=False)
    env["API_DATABASE_CONTEXT_GUARD"] = "true"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=_BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
    )


@contextmanager
def _throwaway_database():
    admin_url = _with_database(_PG_TEST_URL, "postgres")
    database = f"lineage_test_{uuid.uuid4().hex[:12]}"
    db_url = _with_database(_PG_TEST_URL, database)
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            try:
                conn.execute(text(f'CREATE DATABASE "{database}"'))
                conn.execute(text(f'CREATE ROLE "{database}_api" NOLOGIN NOSUPERUSER NOBYPASSRLS'))
            except Exception as exc:  # pragma: no cover - environment dependent
                pytest.skip(f"cannot create throwaway migration database: {exc}")
        yield db_url
    finally:
        with admin.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :database AND pid <> pg_backend_pid()"
                ),
                {"database": database},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
            conn.execute(text(f'DROP ROLE IF EXISTS "{database}_api"'))
        admin.dispose()


@pytest.mark.skipif(not _PG_TEST_URL, reason="v1048 data proof requires Postgres")
def test_v1048_archives_legacy_rows_enforces_lineage_and_downgrades_losslessly():
    with _throwaway_database() as db_url:
        _alembic(db_url, "upgrade", "v1047_patient_referrals")
        engine = create_engine(db_url)
        try:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO clinics (id, name, slug)
                        VALUES (10, 'Lineage Migration Test', 'lineage-migration-test');
                        INSERT INTO patients (
                            id, clinic_id, enrollment_status, enrolled_at
                        )
                        VALUES (20, 10, 'active', NOW());
                        INSERT INTO rehab_sessions (
                            id, patient_id, plan_id, clinic_id, state, started_at,
                            paused_seconds, ended_at, stop_reason, created_at, updated_at
                        )
                        VALUES
                            (
                                7001, 20, NULL, 10, 'completed',
                                '2026-07-22 10:00:00', 60, '2026-07-22 10:20:00',
                                NULL, '2026-07-22 10:00:00', '2026-07-22 10:20:00'
                            ),
                            (
                                7002, 20, NULL, 10, 'stopped',
                                '2026-07-23 11:00:00', 0, '2026-07-23 11:05:00',
                                'synthetic stop', '2026-07-23 11:00:00',
                                '2026-07-23 11:05:00'
                            )
                        """
                    )
                )
        finally:
            engine.dispose()

        _alembic(db_url, "upgrade", "head")
        engine = create_engine(db_url)
        try:
            with engine.connect() as conn:
                assert conn.execute(text("SELECT COUNT(*) FROM rehab_sessions")).scalar_one() == 0
                archived = conn.execute(
                    text(
                        """
                        SELECT original_session_id, state, stop_reason, archive_reason
                        FROM rehab_session_lineage_archive
                        ORDER BY original_session_id
                        """
                    )
                ).all()
                assert archived == [
                    (7001, "completed", None, "legacy_missing_plan_lineage"),
                    (7002, "stopped", "synthetic stop", "legacy_missing_plan_lineage"),
                ]
                nullable = conn.execute(
                    text(
                        """
                        SELECT is_nullable
                        FROM information_schema.columns
                        WHERE table_name = 'rehab_sessions' AND column_name = 'plan_id'
                        """
                    )
                ).scalar_one()
                assert nullable == "NO"
                delete_rule = conn.execute(
                    text(
                        """
                        SELECT delete_rule
                        FROM information_schema.referential_constraints
                        WHERE constraint_name = 'fk_rehab_sessions_plan_id_rehab_plans'
                        """
                    )
                ).scalar_one()
                assert delete_rule == "RESTRICT"
                rls = conn.execute(
                    text(
                        """
                        SELECT relrowsecurity, relforcerowsecurity
                        FROM pg_class
                        WHERE relname = 'rehab_session_lineage_archive'
                        """
                    )
                ).one()
                assert rls == (True, True)
        finally:
            engine.dispose()

        _alembic(db_url, "downgrade", "v1047_patient_referrals")
        engine = create_engine(db_url)
        try:
            with engine.connect() as conn:
                restored = conn.execute(
                    text(
                        """
                        SELECT id, state, stop_reason, plan_id
                        FROM rehab_sessions
                        ORDER BY id
                        """
                    )
                ).all()
                assert restored == [
                    (7001, "completed", None, None),
                    (7002, "stopped", "synthetic stop", None),
                ]
                assert (
                    conn.execute(
                        text("SELECT to_regclass('public.rehab_session_lineage_archive')")
                    ).scalar_one()
                    is None
                )
        finally:
            engine.dispose()
