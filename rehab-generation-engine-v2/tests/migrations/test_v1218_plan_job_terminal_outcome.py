"""v1218 types every settled job once, from its encrypted result, and is idempotent (ROOT-LEDGER S2).

SQLite through alembic's operations (always runs) and the real chain on PostgreSQL as the deploy's
migration role (TEST_DATABASE_URL): rows written at v1217 - a technical-stop draft, a clinical
draft, a complete four-language plan, a plan with incomplete presentations, an undecryptable
result, a running job - are typed by the upgrade, a second run writes nothing, and the downgrade
proves the column is a projection before dropping it.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from tests.migrations._deploy_role_database import PG_TEST_URL, alembic_as_owner, deploy_role_database

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1218_plan_job_terminal_outcome.py"


def _migration():
    spec = importlib.util.spec_from_file_location("v1218", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _encrypt(value) -> str:
    from app.core.encryption import get_encryptor

    return get_encryptor().encrypt(json.dumps(value))


def _plan(state):
    from tests.features.plan_generation.api.review_route_harness import plan

    body = plan(verdict="proceed")
    body["__meta"]["generation_completion"] = {"state": state}
    return body


STOP = {"verdict": "technical_interruption", "phases": [],
        "__meta": {"safety": {"doctor_draft": {"cause": "GENERATION_DRAFT_AI_REQUEST_FAILED"}}}}
QUESTION = {"verdict": "insufficient_information", "phases": [],
            "__meta": {"safety": {"doctor_draft": {"cause": "GENERATION_DRAFT_CLINICAL_QUESTION"}}}}


def _rows():
    return [
        ("stop", "succeeded", _encrypt(STOP), "stopped_technical"),
        ("question", "rejected", _encrypt(QUESTION), "draft_incomplete"),
        ("complete", "approved", _encrypt(_plan("complete")), "completed_four_language"),
        ("partial", "succeeded", _encrypt(_plan("incomplete")), "draft_incomplete"),
        ("unreadable", "succeeded", "not-a-fernet-token", "draft_incomplete"),
        ("running", "running", None, None),
    ]


def _run(conn, fn):
    migration = _migration()
    migration.op = Operations(MigrationContext.configure(conn))
    return getattr(migration, fn)()


def test_sqlite_upgrade_types_every_settled_row_once_and_downgrade_proves_the_projection():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE plan_generation_jobs (id VARCHAR(36) PRIMARY KEY, "
                          "status VARCHAR(32) NOT NULL, result_json BLOB)"))
        for job_id, status, cipher, _ in _rows():
            conn.execute(text("INSERT INTO plan_generation_jobs VALUES (:i, :s, :r)"),
                         {"i": job_id, "s": status, "r": cipher.encode() if cipher else None})
        _run(conn, "upgrade")
        got = dict(conn.execute(text("SELECT id, outcome FROM plan_generation_jobs")).fetchall())
        assert got == {job_id: expected for job_id, _, _, expected in _rows()}
        assert _migration().backfill(conn) == 0  # idempotent: nothing left to type
        _run(conn, "downgrade")
        assert "outcome" not in {c["name"] for c in inspect(conn).get_columns("plan_generation_jobs")}


def test_sqlite_downgrade_refuses_an_outcome_its_result_does_not_carry():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE plan_generation_jobs (id VARCHAR(36) PRIMARY KEY, "
                          "status VARCHAR(32) NOT NULL, result_json BLOB)"))
        conn.execute(text("INSERT INTO plan_generation_jobs VALUES ('j', 'succeeded', :r)"),
                     {"r": _encrypt(STOP).encode()})
        _run(conn, "upgrade")
        conn.execute(text("UPDATE plan_generation_jobs SET outcome = 'completed_four_language'"))
        with pytest.raises(RuntimeError, match="v1218 downgrade refused"):
            _run(conn, "downgrade")


def test_the_model_maps_the_column_and_its_vocabulary():
    from app.features.plan_generation.application.generation_outcome import TERMINAL_OUTCOMES
    from app.models.plan_generation_job import JOB_OUTCOMES, PlanGenerationJob

    assert "outcome" in PlanGenerationJob.__table__.columns
    assert tuple(JOB_OUTCOMES) == tuple(TERMINAL_OUTCOMES)


@pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")
def test_postgres_upgrade_from_v1217_with_history_then_round_trip():
    with deploy_role_database("v1218") as db:
        alembic_as_owner(db, "upgrade", "v1217_daily_log_clinic_follows_patient")
        su = create_engine(db.superuser_url)
        try:
            with su.begin() as conn:
                conn.execute(text("SET session_replication_role = replica"))  # history rows, no parents
                for job_id, status, cipher, _ in _rows():
                    conn.execute(text(
                        "INSERT INTO plan_generation_jobs (id, doctor_id, clinic_id, request_payload, request_hash, "
                        "status, result_json, attempt_count, edit_count) VALUES (:i, 1, 1, :p, 'h-' || :i, :s, :r, 0, 0)"),
                        {"i": job_id, "s": status, "p": _encrypt({}).encode(),
                         "r": cipher.encode() if cipher else None})
            alembic_as_owner(db, "upgrade", "head")
            with su.connect() as conn:
                got = dict(conn.execute(text("SELECT id, outcome FROM plan_generation_jobs")).fetchall())
                check = conn.execute(text(
                    "SELECT count(*) FROM pg_constraint WHERE conname = 'ck_plan_generation_jobs_outcome'")).scalar()
            assert got == {job_id: expected for job_id, _, _, expected in _rows()}
            assert check == 1
            alembic_as_owner(db, "downgrade", "v1217_daily_log_clinic_follows_patient")
            alembic_as_owner(db, "upgrade", "head")
            with su.connect() as conn:
                again = dict(conn.execute(text("SELECT id, outcome FROM plan_generation_jobs")).fetchall())
            assert again == got
            with pytest.raises(Exception, match="ck_plan_generation_jobs_outcome"):
                with su.begin() as conn:
                    conn.execute(text("UPDATE plan_generation_jobs SET outcome = 'completed' WHERE id = 'stop'"))
        finally:
            su.dispose()
