"""E4-1 and OM-32/R1-04 on PostgreSQL with the deploy's roles.

E4-1: after `alembic upgrade head` as the migration role (neither superuser nor BYPASSRLS),
the admission guard exists and, called by the API role, counts every clinic's queued and
running jobs. v1146 used to raise for that role; the first fix skipped the install, so every
deployed database answered `guard_unavailable` on every enqueue. The function now scopes its
own count (SET app.bypass_rls/app.clinic_id on the definer function), so it needs no
privileged owner.

OM-32: a session with no clinic context (a script or background enqueue: rls_session sets only
app.bypass_rls) got 'Generation admission scope mismatch' from the guard, which the
application turns into the operator alert `guard_unavailable` for every such job. The caller
now names the target clinic for the guard call only and restores the session afterwards; an
API session bound to another clinic is still refused.
"""
from __future__ import annotations

import time

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db.generation_admission import configure_generation_admission
from app.features.plan_generation.infrastructure import admission
from tests.migrations._deploy_role_database import (
    PG_TEST_URL,
    alembic_as_owner,
    deploy_role_database,
)

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")

_LIMITS = {"configured": True, "global_limit": 3, "clinic_limit": 2, "retry_after_seconds": 1}


def _seed(superuser_url: str) -> None:
    engine = create_engine(superuser_url)
    try:
        with engine.begin() as conn:
            configure_generation_admission(conn, global_limit=3, clinic_limit=2)
            conn.execute(text("SET LOCAL session_replication_role = replica"))
            conn.execute(text(
                "INSERT INTO plan_generation_jobs "
                "(id, status, doctor_id, clinic_id, request_hash, request_payload, created_at) VALUES "
                "('adm-1', 'queued', 1, 11, 'h1', decode('00', 'hex'), now()), "
                "('adm-2', 'running', 1, 11, 'h2', decode('00', 'hex'), now()), "
                "('adm-3', 'queued', 1, 12, 'h3', decode('00', 'hex'), now())"))
    finally:
        engine.dispose()


def _check(app_url: str, settings: dict[str, str], clinic_id: int):
    engine = create_engine(app_url)
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        for name, value in settings.items():
            db.execute(text("SELECT set_config(:n, :v, true)"), {"n": name, "v": value})
        started = time.perf_counter()
        outcome = admission.require_capacity(db, clinic_id=clinic_id)
        elapsed = time.perf_counter() - started
        after = db.execute(text("SELECT COALESCE(current_setting('app.clinic_id', true), '')")).scalar()
        db.rollback()
        return outcome, elapsed, after
    finally:
        db.close()
        engine.dispose()


def test_the_api_role_and_script_sessions_get_an_authoritative_answer(monkeypatch):
    monkeypatch.setattr(admission, "capacity_configuration", lambda: dict(_LIMITS))
    monkeypatch.setattr(admission, "note_daily_budget", lambda db, clinic_id: False)
    with deploy_role_database("o47adm") as db:
        alembic_as_owner(db, "upgrade", "head")
        _seed(db.superuser_url)

        # API request bound to clinic 12: the guard sees all three jobs (global bound 3).
        outcome, elapsed, _ = _check(db.app_url, {"app.clinic_id": "12"}, 12)
        assert outcome == "global_full", outcome
        assert elapsed < 1.0, elapsed

        # Script / background enqueue: only app.bypass_rls (rls_session.py), no clinic.
        outcome, elapsed, after = _check(db.app_url, {"app.bypass_rls": "on"}, 11)
        assert outcome == "global_full", outcome
        assert elapsed < 1.0, elapsed
        assert after == "", "the session's clinic context must be restored after the call"

        # An API session bound to clinic 11 may not ask about clinic 12.
        outcome, _, _ = _check(db.app_url, {"app.clinic_id": "11"}, 12)
        assert outcome == "guard_unavailable", outcome


def test_the_guard_counts_per_clinic_for_the_api_role(monkeypatch):
    monkeypatch.setattr(admission, "capacity_configuration",
                        lambda: {**_LIMITS, "global_limit": 10, "clinic_limit": 2})
    monkeypatch.setattr(admission, "note_daily_budget", lambda db, clinic_id: False)
    with deploy_role_database("o47adm2") as db:
        alembic_as_owner(db, "upgrade", "head")
        engine = create_engine(db.superuser_url)
        try:
            with engine.begin() as conn:
                configure_generation_admission(conn, global_limit=10, clinic_limit=2)
                conn.execute(text("SET LOCAL session_replication_role = replica"))
                conn.execute(text(
                    "INSERT INTO plan_generation_jobs "
                    "(id, status, doctor_id, clinic_id, request_hash, request_payload, created_at) VALUES "
                    "('c-1', 'queued', 1, 21, 'h1', decode('00', 'hex'), now()), "
                    "('c-2', 'queued', 1, 21, 'h2', decode('00', 'hex'), now())"))
        finally:
            engine.dispose()
        assert _check(db.app_url, {"app.clinic_id": "21"}, 21)[0] == "clinic_full"
        assert _check(db.app_url, {"app.clinic_id": "22"}, 22)[0] == "available"
