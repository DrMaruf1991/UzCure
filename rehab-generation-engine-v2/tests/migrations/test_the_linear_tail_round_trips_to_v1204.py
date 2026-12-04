"""The linearized tail (v1205 -> ... -> v1213 -> v1214) round-trips to v1204 on a clean database.

Preview is at v1204_native_media_access (read-only check, 2026-10-08); none of
the tail revisions ran on a persistent database. As the deploy's migration role
(NOSUPERUSER, NOBYPASSRLS) on an empty PostgreSQL database: `upgrade head`,
`downgrade v1204_native_media_access`, `upgrade head` again -- each tail
revision's objects exist at head, are gone at v1204, and are back afterwards. The patient
consent-for-AI table exists at v1204 under its original name, v1213 renames it and v1214 drops it
(tests/migrations/test_v1214_drop_ai_consent_table.py proves that drop both ways).
"""
from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from tests.migrations._deploy_role_database import PG_TEST_URL, alembic_as_owner, deploy_role_database

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")

BASE = "v1204_native_media_access"
HEAD = (Path(__file__).resolve().parents[2] / "alembic" / "HEAD").read_text(encoding="utf-8").strip()
PROBE = """SELECT
  (SELECT version_num FROM alembic_version),
  to_regclass('public.daily_log_reviews') IS NOT NULL,
  EXISTS (SELECT 1 FROM information_schema.columns
          WHERE table_name='plan_generation_jobs' AND column_name='engine_commit'),
  EXISTS (SELECT 1 FROM pg_policies WHERE tablename='managed_media_objects'
          AND policyname='native_identity_catalogue_insert'),
  to_regclass('public.exercise_media_registrations') IS NOT NULL,
  (SELECT count(*) FROM pg_policies WHERE tablename='exercise_media_registrations'),
  COALESCE((SELECT relforcerowsecurity FROM pg_class WHERE relname='exercise_media_registrations'), false),
  to_regclass('public.retired_consent_records') IS NOT NULL,
  to_regclass('public.ai_consents') IS NOT NULL,
  EXISTS (SELECT 1 FROM information_schema.columns
          WHERE table_name='plan_generation_calls' AND column_name='payload_erased_at'),
  EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='trg_detach_generation_accounting')
"""


def _state(url):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return tuple(conn.execute(text(PROBE)).one())
    finally:
        engine.dispose()


def test_upgrade_downgrade_to_v1204_and_upgrade_again():
    with deploy_role_database("lin") as db:
        alembic_as_owner(db, "upgrade", "head")
        assert _state(db.superuser_url) == (HEAD, True, True, True, True, 2, True, False, False, True, True)
        alembic_as_owner(db, "downgrade", BASE)
        assert _state(db.superuser_url) == (BASE, False, False, False, False, 0, False, False, True, False, False)
        alembic_as_owner(db, "upgrade", "head")
        assert _state(db.superuser_url) == (HEAD, True, True, True, True, 2, True, False, False, True, True)
