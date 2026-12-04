"""PostgreSQL data-preservation proof for v1060 diagnosis encryption."""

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

from app.core.encryption import get_encryptor

_PG_TEST_URL = os.environ.get("TEST_DATABASE_URL")
_BACKEND_DIR = Path(__file__).resolve().parents[2]
_PRECISE_JSON = '{"confidence":0.123456789012345678901234567890123456789}'
_PREFIX_COLLISION = "gAAAA is a valid plaintext diagnosis prefix"


def _with_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", parts.query, parts.fragment))


def _alembic(db_url: str, *args: str) -> None:
    env = dict(os.environ)
    env.update({"DATABASE_URL": db_url, "TEST_DATABASE_URL": db_url})
    # The deployed split-role contract (v1145): migrations run as the admin
    # URL and APP_DATABASE_URL names a separate non-bypass API role, created
    # per throwaway database below. The superuser URL as the API role made
    # v1145 refuse: "requires a non-bypass database role".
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
    database = f"v1060_test_{uuid.uuid4().hex[:12]}"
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


@pytest.mark.skipif(not _PG_TEST_URL, reason="v1060 data proof requires Postgres")
def test_v1060_encrypts_losslessly_and_downgrades_losslessly():
    with _throwaway_database() as db_url:
        _alembic(db_url, "upgrade", "v1058_encrypt_remaining_phi_inplace")
        engine = create_engine(db_url)
        try:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO clinics "
                        "(id,name,slug,country,max_patients,max_doctors,is_active,plan_tier) "
                        "VALUES (910001,'v1060 Test','v1060-test','UZ',100,20,true,'standard')"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO users "
                        "(id,phone_verified,role,is_active,created_at,updated_at) "
                        "VALUES (910001,true,'patient',true,now(),now())"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO patients (id,clinic_id,user_id,enrollment_status) "
                        "VALUES (910001,910001,910001,'active')"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO baseline_assessments "
                        "(patient_id,primary_diagnosis,secondary_diagnoses,functional_level) "
                        "VALUES (910001,:primary,CAST(:secondary AS JSON),'independent')"
                    ),
                    {
                        "primary": get_encryptor().encrypt("Precision test"),
                        "secondary": _PRECISE_JSON,
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO rehab_plans "
                        "(version_number,clinic_id,patient_id,diagnosis) "
                        "VALUES (1.0,910001,910001,:diagnosis)"
                    ),
                    {"diagnosis": _PREFIX_COLLISION},
                )
        finally:
            engine.dispose()

        _alembic(db_url, "upgrade", "head")
        engine = create_engine(db_url)
        try:
            with engine.connect() as conn:
                diagnosis, diagnosis_hash = conn.execute(
                    text("SELECT diagnosis,diagnosis_hash FROM rehab_plans WHERE patient_id=910001")
                ).one()
                assert get_encryptor().decrypt(diagnosis) == _PREFIX_COLLISION
                assert diagnosis_hash.startswith("v1:") and len(diagnosis_hash) == 67
                encrypted_json = conn.execute(
                    text(
                        "SELECT secondary_diagnoses FROM baseline_assessments "
                        "WHERE patient_id=910001"
                    )
                ).scalar_one()
                assert get_encryptor().decrypt(bytes(encrypted_json).decode()) == _PRECISE_JSON
        finally:
            engine.dispose()

        _alembic(db_url, "downgrade", "v1059_reset_assignment_guard_false_positives")
        engine = create_engine(db_url)
        try:
            with engine.connect() as conn:
                assert (
                    conn.execute(
                        text("SELECT diagnosis FROM rehab_plans WHERE patient_id=910001")
                    ).scalar_one()
                    == _PREFIX_COLLISION
                )
                assert (
                    conn.execute(
                        text(
                            "SELECT secondary_diagnoses::text FROM baseline_assessments "
                            "WHERE patient_id=910001"
                        )
                    ).scalar_one()
                    == _PRECISE_JSON
                )
        finally:
            engine.dispose()
