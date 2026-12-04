"""DD-8: a registry row in a patient's live plan cannot be deactivated.

v610's guard read `plan_item_evidence`, a table no engine plan writes; engine
plans keep their exercises in `plan_exercises`. The behaviour test needs
PostgreSQL (plpgsql trigger) and runs with TEST_DATABASE_URL on a local or
isolated verifier database; the contract test runs everywhere.
"""

from __future__ import annotations

import importlib.util
import os
import re
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan

_ROOT = Path(__file__).resolve().parents[2]
_PATH = _ROOT / "alembic/versions/v1171_deactivation_guard_reads_plan_exercises.py"
PG_URL = os.environ.get("TEST_DATABASE_URL", "")


def _migration():
    spec = importlib.util.spec_from_file_location("v1171", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _canonical_plan_statuses() -> set[str]:
    for constraint in RehabPlan.__table__.constraints:
        if getattr(constraint, "name", None) == "ck_rehab_plans_status_canonical":
            return set(re.findall(r"'([a-z_]+)'", str(constraint.sqltext)))
    raise AssertionError("ck_rehab_plans_status_canonical is gone")


def test_the_guard_reads_the_table_engine_plans_write():
    migration = _migration()
    body = migration.GUARD_FUNCTION
    assert "plan_item_evidence" not in body and "evidence_ledger" not in body
    assert PlanExercise.__tablename__ in body and RehabPlan.__tablename__ in body
    live = set(migration.LIVE_PLAN_STATUSES)
    assert live <= _canonical_plan_statuses(), "a live status the plan CHECK does not allow"
    assert live == {"approved", "delivered", "active", "paused"}
    # Downgrade restores exactly what v610 installed.
    v610 = (_ROOT / "alembic/versions/v610_evidence_architecture.py").read_text(encoding="utf-8")
    assert " ".join(migration.V610_FUNCTION.split()) in " ".join(v610.split())


def _isolated_pg_url() -> str:
    parsed = make_url(PG_URL)
    isolated = (
        parsed.host == "postgres-test"
        and parsed.database == "uzcure_release_test"
        and os.environ.get("ENVIRONMENT") == "test"
    )
    assert parsed.host in {"localhost", "127.0.0.1"} or isolated
    return PG_URL


@pytest.mark.skipif("postgresql" not in PG_URL, reason="Requires isolated PostgreSQL")
def test_a_live_plan_holds_its_exercise_and_an_ended_plan_does_not(monkeypatch):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    schema = f"v1171_{uuid.uuid4().hex[:10]}"
    engine = create_engine(_isolated_pg_url())
    try:
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
            conn.execute(text(f"SET LOCAL search_path TO {schema}"))
            conn.execute(text(
                "CREATE TABLE exercise_library (exercise_id varchar(100) PRIMARY KEY, is_active boolean)"
            ))
            conn.execute(text("CREATE TABLE rehab_plans (id serial PRIMARY KEY, status varchar(30))"))
            conn.execute(text(
                "CREATE TABLE plan_exercises (id serial PRIMARY KEY, plan_id int REFERENCES rehab_plans(id), "
                "exercise_id varchar(100), is_active boolean DEFAULT true)"
            ))
            conn.execute(text(
                "INSERT INTO exercise_library VALUES ('LIVE_001', true), ('ENDED_001', true), ('FREE_001', true)"
            ))
            conn.execute(text("INSERT INTO rehab_plans (id, status) VALUES (1, 'active'), (2, 'completed')"))
            conn.execute(text(
                "INSERT INTO plan_exercises (plan_id, exercise_id) VALUES (1, 'LIVE_001'), (2, 'ENDED_001')"
            ))
            migration = _migration()
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(conn)))
            migration.upgrade()
        with engine.connect() as conn:
            conn.execute(text(f"SET search_path TO {schema}"))
            # SET autobegins a transaction; a session-level SET survives the commit,
            # and the begin() blocks below need no transaction open (never run on
            # PostgreSQL before 2026-10-05: it raised InvalidRequestError here).
            conn.commit()
            with pytest.raises(Exception, match="live plan"):
                with conn.begin():
                    conn.execute(text("UPDATE exercise_library SET is_active = false WHERE exercise_id = 'LIVE_001'"))
            with conn.begin():
                conn.execute(text(
                    "UPDATE exercise_library SET is_active = false WHERE exercise_id IN ('ENDED_001', 'FREE_001')"
                ))
    finally:
        with engine.begin() as teardown:
            teardown.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        engine.dispose()
