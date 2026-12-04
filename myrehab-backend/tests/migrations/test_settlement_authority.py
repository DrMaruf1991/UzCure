"""The settlement authority migration does not invent historical authority."""

import sys

import pytest
from sqlalchemy import create_engine, text

from tests.migrations.test_schema_drift_gate import _PG_TEST_URL, _run, _throwaway_migrated_db

pytestmark = pytest.mark.skipif(not _PG_TEST_URL, reason="requires isolated test PostgreSQL")


def test_settlement_authority_upgrade_rollback_keeps_unattested_history_untrusted():
    with _throwaway_migrated_db() as (url, _):
        engine = create_engine(url)
        with engine.begin() as db:
            assert (
                db.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "v1149_settlement_authority"
            )
            assert db.execute(
                text(
                    "SELECT NOT prosecdef FROM pg_proc WHERE oid='public.enforce_generation_settlement_authority()'::regprocedure"
                )
            ).scalar_one()
            role = db.execute(text("SELECT current_user")).scalar_one()
            event_id = db.execute(
                text(
                    "INSERT INTO plan_generation_events(job_id,from_state,to_state,event_type,meta) VALUES('migration-fixture','failed','failed','historical_dispatch_settled','{}') RETURNING id"
                )
            ).scalar_one()
            assert (
                db.execute(
                    text("SELECT settlement_db_role FROM plan_generation_events WHERE id=:id"),
                    {"id": event_id},
                ).scalar_one()
                == role
            )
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
                    "INSERT INTO plan_generation_events(job_id,from_state,to_state,event_type,meta) VALUES('old-writer-fixture','failed','failed','historical_dispatch_settled','{}')"
                )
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
        engine.dispose()
