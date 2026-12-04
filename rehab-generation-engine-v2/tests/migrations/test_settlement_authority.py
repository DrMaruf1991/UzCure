"""The settlement authority migration does not invent historical authority.

A settled event is append-only while its job exists; since v1150 it goes
together with its job (retention, erasure), never on its own.
"""

import sys
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from tests.migrations.test_schema_drift_gate import _PG_TEST_URL, _run, _throwaway_migrated_db

pytestmark = pytest.mark.skipif(not _PG_TEST_URL, reason="requires isolated test PostgreSQL")


def _job(db) -> str:
    clinic = db.execute(
        text("INSERT INTO clinics (name, slug) VALUES ('Settlement', :s) RETURNING id"),
        {"s": "settle_" + uuid.uuid4().hex[:8]},
    ).scalar_one()
    doctor = db.execute(
        text("INSERT INTO users (role, is_active, hashed_password) VALUES ('doctor', true, 'x') RETURNING id")
    ).scalar_one()
    job = str(uuid.uuid4())
    db.execute(
        text(
            "INSERT INTO plan_generation_jobs (id, doctor_id, clinic_id, request_payload, request_hash, status) "
            "VALUES (:j, :d, :c, 'ciphertext', :h, 'failed')"
        ),
        {"j": job, "d": doctor, "c": clinic, "h": "e" * 64},
    )
    return job


def test_settlement_authority_upgrade_rollback_keeps_unattested_history_untrusted():
    with _throwaway_migrated_db() as (url, _):
        engine = create_engine(url)
        with engine.begin() as db:
            # At the chain's head, whatever revision that is (a literal broke with every new migration).
            from pathlib import Path

            from alembic.config import Config
            from alembic.script import ScriptDirectory

            root = Path(__file__).resolve().parents[2]
            config = Config(str(root / "alembic.ini"))
            config.set_main_option("script_location", str(root / "alembic"))
            head = ScriptDirectory.from_config(config).get_current_head()
            assert db.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == head
            assert db.execute(
                text(
                    "SELECT NOT prosecdef FROM pg_proc WHERE oid='public.enforce_generation_settlement_authority()'::regprocedure"
                )
            ).scalar_one()
            role = db.execute(text("SELECT current_user")).scalar_one()
            job = _job(db)
            event_id = db.execute(
                text(
                    "INSERT INTO plan_generation_events(job_id,from_state,to_state,event_type,meta) VALUES(:j,'failed','failed','historical_dispatch_settled','{}') RETURNING id"
                ),
                {"j": job},
            ).scalar_one()
            assert (
                db.execute(
                    text("SELECT settlement_db_role FROM plan_generation_events WHERE id=:id"),
                    {"id": event_id},
                ).scalar_one()
                == role
            )
        # While its job exists the settlement cannot be removed, even by a superuser.
        with pytest.raises(DBAPIError, match="append-only"):
            with engine.begin() as db:
                db.execute(text("DELETE FROM plan_generation_events WHERE id=:id"), {"id": event_id})
        result = _run(
            [sys.executable, "-m", "alembic", "downgrade", "v1148_paid_call_reservation_identity"],
            url,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        with engine.begin() as db:
            assert (
                db.execute(
                    text(
                        "SELECT count(*) FROM information_schema.columns WHERE table_name='plan_generation_events' AND column_name='settlement_db_role'"
                    )
                ).scalar_one()
                == 0
            )
            db.execute(
                text(
                    "INSERT INTO plan_generation_events(job_id,from_state,to_state,event_type,meta) VALUES(:j,'failed','failed','historical_dispatch_settled','{}')"
                ),
                {"j": job},
            )
        for _ in range(2):
            result = _run([sys.executable, "-m", "alembic", "upgrade", "head"], url)
            assert result.returncode == 0, result.stdout + result.stderr
        with engine.connect() as db:
            assert db.execute(text("SELECT count(*) FROM plan_generation_events")).scalar_one() == 2
            assert (
                db.execute(
                    text(
                        "SELECT count(*) FROM plan_generation_events WHERE settlement_db_role IS NOT NULL OR settlement_session_role IS NOT NULL"
                    )
                ).scalar_one()
                == 0
            )
        # The job goes; its settlements go with it.
        with engine.begin() as db:
            db.execute(text("DELETE FROM plan_generation_jobs WHERE id=:j"), {"j": job})
        with engine.connect() as db:
            assert db.execute(text("SELECT count(*) FROM plan_generation_events")).scalar_one() == 0
        engine.dispose()
