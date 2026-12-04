"""E5 / v1086: the pre-edit plans stored in v1085's TEXT column are converted, not dropped.

v1085 first shipped `plan_generation_jobs.original_result_json` as TEXT. EncryptedJSON binds
the Fernet ciphertext as BYTES; psycopg2 sends a bytea literal and PostgreSQL's assignment
cast stores its text form ('\\x' + hex). v1086 dropped and recreated the column, destroying
every preserved original although each was recoverable with decode(substr(v, 3), 'hex').
"""
from __future__ import annotations

import json

import psycopg2
import pytest
from sqlalchemy import create_engine, text

from app.core.encryption import get_encryptor
from tests.migrations._deploy_role_database import (
    PG_TEST_URL,
    alembic_as_owner,
    deploy_role_database,
)

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")


def test_v1086_keeps_every_preserved_original_plan():
    original = {"plan": {"title": "Original before the doctor's edit"}, "language": "uz-cyrl"}
    ciphertext = get_encryptor().encrypt(json.dumps(original)).encode("utf-8")
    with deploy_role_database("o47v1086") as db:
        alembic_as_owner(db, "upgrade", "v1085_preserve_pre_edit_plan")
        engine = create_engine(db.superuser_url)
        try:
            with engine.begin() as conn:
                # The shape v1085 first shipped on staging/production.
                conn.execute(text(
                    "ALTER TABLE plan_generation_jobs ALTER COLUMN original_result_json TYPE TEXT "
                    "USING NULL"))
                conn.execute(text("ALTER TABLE plan_generation_jobs DISABLE TRIGGER ALL"))
                conn.execute(text(
                    "INSERT INTO plan_generation_jobs "
                    "(id, status, doctor_id, clinic_id, request_hash, request_payload, created_at) "
                    "SELECT j, 'succeeded', 1, 1, j, decode('00', 'hex'), now() "
                    "FROM unnest(ARRAY['job-v1086-a', 'job-v1086-b', 'job-v1086-c']) AS j"))
        finally:
            engine.dispose()
        # The application's write: ciphertext BYTES bound by psycopg2, as EncryptedJSON does.
        raw = psycopg2.connect(db.superuser_url)
        try:
            with raw, raw.cursor() as cur:
                cur.execute(
                    "UPDATE plan_generation_jobs SET original_result_json = %s WHERE id = 'job-v1086-a'",
                    (ciphertext,))
                cur.execute(
                    "UPDATE plan_generation_jobs SET original_result_json = 'not ciphertext' "
                    "WHERE id = 'job-v1086-b'")
                cur.execute("SELECT original_result_json FROM plan_generation_jobs WHERE id='job-v1086-a'")
                stored = cur.fetchone()[0]
        finally:
            raw.close()
        assert stored.startswith("\\x"), stored[:20]

        alembic_as_owner(db, "upgrade", "v1086_fix_pre_edit_plan_column_type")
        engine = create_engine(db.superuser_url)
        try:
            with engine.connect() as conn:
                rows = dict(conn.execute(text(
                    "SELECT id, original_result_json FROM plan_generation_jobs ORDER BY id")).all())
                column_type = conn.execute(text(
                    "SELECT data_type FROM information_schema.columns "
                    "WHERE table_name='plan_generation_jobs' AND column_name='original_result_json'"
                )).scalar_one()
        finally:
            engine.dispose()
        assert column_type == "bytea"
        assert bytes(rows["job-v1086-a"]) == ciphertext
        assert json.loads(get_encryptor().decrypt(bytes(rows["job-v1086-a"]))) == original
        assert rows["job-v1086-b"] is None  # not the application's write: nothing substituted
        assert rows["job-v1086-c"] is None

        # The downgrade keeps the column (v1085's own, correct shape) and its values.
        alembic_as_owner(db, "downgrade", "v1085_preserve_pre_edit_plan")
        engine = create_engine(db.superuser_url)
        try:
            with engine.connect() as conn:
                kept = conn.execute(text(
                    "SELECT original_result_json FROM plan_generation_jobs WHERE id='job-v1086-a'"
                )).scalar_one()
        finally:
            engine.dispose()
        assert bytes(kept) == ciphertext
