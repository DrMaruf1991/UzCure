"""v1135 gives every specialty change request its state, recovering the ones F1 hid.

Runs the real migration in an isolated PostgreSQL schema (TEST_DATABASE_URL on localhost).
"""

from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

PG_URL = os.environ.get("TEST_DATABASE_URL", "")
_PATH = (
    Path(__file__).resolve().parents[2] / "alembic/versions/v1135_specialty_change_request_state.py"
)

# (audit id, doctor id, resulting_status, reason, minutes after start)
_ROWS = [
    (1, 1, "pending_review", "specialty_change_requires_review", 1),
    (2, 1, "verified", "auto_confirmed_by_system_admin_policy", 2),  # F1: must stay open
    (3, 2, "pending_review", "specialty_change_requires_review", 1),
    (4, 2, "verified", "specialty_change_approved", 2),
    (5, 3, "pending_review", "specialty_change_requires_review", 1),
    (6, 3, "pending_review", "specialty_change_requires_review", 2),
    (7, 4, "pending_review", "specialty_change_requires_review", 1),
    (8, 4, "verified", "assigned_by_system_admin", 2),
    (9, 5, "pending_review", "specialty_change_requires_review", 1),
    (10, 5, "verified", "specialty_change_rejected", 2),
    (11, 6, "pending", "initial_declaration", 1),
]
_EXPECTED = {
    1: "open",
    2: None,
    3: "approved",
    4: None,
    5: "superseded",
    6: "open",
    7: "superseded",
    8: None,
    9: "rejected",
    10: None,
    11: None,
}


@pytest.mark.skipif("postgresql" not in PG_URL, reason="Requires isolated PostgreSQL")
def test_the_backfill_opens_exactly_the_unresolved_newest_request(monkeypatch):
    assert make_url(PG_URL).host in {"localhost", "127.0.0.1"}, "mutating probe needs local PG"
    schema = f"v1135_{uuid.uuid4().hex[:10]}"
    engine = create_engine(PG_URL)
    try:
        with engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            connection.execute(text(f"SET LOCAL search_path TO {schema}"))
            connection.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
            connection.execute(text("CREATE TABLE doctors (id INTEGER PRIMARY KEY)"))
            connection.execute(
                text(
                    "CREATE TABLE doctor_specialty_audits (id INTEGER PRIMARY KEY, "
                    "doctor_id INTEGER REFERENCES doctors(id), changed_by_user_id INTEGER, "
                    "requested_specialty VARCHAR(100), resulting_status VARCHAR(24), "
                    "reason VARCHAR(80), created_at TIMESTAMPTZ)"
                )
            )
            connection.execute(text("INSERT INTO users (id) VALUES (1)"))
            connection.execute(text("INSERT INTO doctors (id) SELECT generate_series(1, 6)"))
            connection.execute(
                text(
                    "INSERT INTO doctor_specialty_audits (id, doctor_id, changed_by_user_id, "
                    "requested_specialty, resulting_status, reason, created_at) VALUES "
                    "(:id, :doctor, 1, 'x', :status, :reason, "
                    "TIMESTAMPTZ '2026-09-01 00:00:00+00' + make_interval(mins => :minutes))"
                ),
                [dict(id=i, doctor=d, status=s, reason=r, minutes=m) for i, d, s, r, m in _ROWS],
            )

            spec = importlib.util.spec_from_file_location("v1135", _PATH)
            migration = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(migration)
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
            migration.upgrade()

            states = dict(
                connection.execute(
                    text("SELECT id, request_state FROM doctor_specialty_audits")
                ).all()
            )
            assert states == _EXPECTED

            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(
                        text(
                            "INSERT INTO doctor_specialty_audits (id, doctor_id, changed_by_user_id, "
                            "requested_specialty, resulting_status, reason, created_at, request_state) "
                            "VALUES (99, 1, 1, 'y', 'pending_review', 'r', now(), 'open')"
                        )
                    )
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    finally:
        engine.dispose()
