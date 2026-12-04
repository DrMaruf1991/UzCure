"""v1130 collapses existing single-flight violators before building its index.

It is the only change P2-T7 makes to production data, so it runs here on
SQLite and, with TEST_DATABASE_URL naming a local PostgreSQL, in an isolated
schema on PostgreSQL.
"""

from __future__ import annotations

import importlib.util
import os
import time
import uuid
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models.plan_generation_event import PlanGenerationEvent
from tests.fixture_schema import create_tables

PG_URL = os.environ.get("TEST_DATABASE_URL", "")
_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/v1130_patient_single_flight.py"

# (id, clinic_id, patient_id, status, created_at)
_ROWS = [
    ("a", 1, 1, "queued", "2026-01-01 00:00:00"),  # older queued loses to a running row
    ("b", 1, 1, "running", "2026-01-02 00:00:00"),
    ("c", 1, 1, "queued", "2026-01-03 00:00:00"),
    ("d", 1, 2, "queued", "2026-01-02 00:00:00"),  # no running row: the oldest is kept
    ("e", 1, 2, "queued", "2026-01-01 00:00:00"),
    ("f", 2, 2, "queued", "2026-01-01 00:00:00"),  # another clinic
    ("g", 1, None, "queued", "2026-01-01 00:00:00"),  # no patient never collides
    ("h", 1, None, "queued", "2026-01-01 00:00:00"),
    ("i", 1, 1, "succeeded", "2025-01-01 00:00:00"),  # terminal history
]
_COLLAPSED = {"a", "c", "d"}


def _load_migration(monkeypatch, connection):
    spec = importlib.util.spec_from_file_location("v1130_patient_single_flight", _PATH)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
    return migration


def _seed(connection):
    # The pre-v1130 shape: the columns the collapse reads and writes, no index.
    connection.execute(
        text(
            "CREATE TABLE plan_generation_jobs (id VARCHAR(36) PRIMARY KEY, clinic_id INTEGER, "
            "patient_id INTEGER, status VARCHAR(32), created_at TIMESTAMP, "
            "completed_at TIMESTAMP, cancellation_reason VARCHAR(200))"
        )
    )
    create_tables(connection, PlanGenerationEvent)
    connection.execute(
        text(
            "INSERT INTO plan_generation_jobs (id, clinic_id, patient_id, status, created_at) "
            "VALUES (:id, :clinic_id, :patient_id, :status, :created_at)"
        ),
        [dict(zip(("id", "clinic_id", "patient_id", "status", "created_at"), r)) for r in _ROWS],
    )


def _upgrade_twice_and_check(migration, connection):
    for _ in range(2):  # the second upgrade must change nothing
        migration.upgrade()
        rows = connection.execute(
            text("SELECT id, status, cancellation_reason, completed_at FROM plan_generation_jobs")
        ).all()
        assert {r.id: r.status for r in rows} == {
            job_id: ("cancelled" if job_id in _COLLAPSED else status)
            for job_id, _, _, status, _ in _ROWS
        }
        for r in rows:
            if r.id in _COLLAPSED:
                assert r.cancellation_reason == "collapsed_patient_single_flight_v1130"
                assert r.completed_at is not None
            else:
                assert r.cancellation_reason is None and r.completed_at is None
        events = connection.execute(
            text("SELECT job_id, from_state, to_state, event_type FROM plan_generation_events")
        ).all()
        assert sorted(e.job_id for e in events) == sorted(_COLLAPSED)
        assert {(e.from_state, e.to_state, e.event_type) for e in events} == {
            ("running|queued", "cancelled", "collapsed_patient_single_flight")
        }
    with pytest.raises(IntegrityError):
        with connection.begin_nested():
            connection.execute(
                text(
                    "INSERT INTO plan_generation_jobs (id, clinic_id, patient_id, status) "
                    "VALUES ('z', 1, 2, 'queued')"
                )
            )


@pytest.mark.parametrize("update_returning", [True, False])
def test_the_collapse_keeps_one_active_job_per_patient_on_sqlite(monkeypatch, update_returning):
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            # False covers a dialect without UPDATE ... RETURNING.
            monkeypatch.setattr(connection.dialect, "update_returning", update_returning)
            _seed(connection)
            _upgrade_twice_and_check(_load_migration(monkeypatch, connection), connection)
    finally:
        engine.dispose()


def test_the_table_lock_is_bounded_before_it_is_taken(monkeypatch):
    """Queued behind one long transaction, the lock stalled every writer to the
    table (enqueue, heartbeat, progress, cancel) with no bound: v1132 and v1133
    bound theirs, but v1130 runs first in the same transaction (review M3)."""
    from types import SimpleNamespace

    ran: list[str] = []
    result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
    bind = SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql", update_returning=True),
        execute=lambda statement, *args: ran.append(str(statement)) or result,
    )
    migration = _load_migration(monkeypatch, create_engine("sqlite://").connect())
    monkeypatch.setattr(migration, "_has_index", lambda bind: False)
    monkeypatch.setattr(
        migration,
        "op",
        SimpleNamespace(get_bind=lambda: bind, create_index=lambda *a, **k: None),
    )
    migration.upgrade()
    assert ran[0] == "SET LOCAL lock_timeout = '5s'"
    assert ran[1].startswith("LOCK TABLE")


def _isolated_pg_url() -> str:
    parsed = make_url(PG_URL)
    isolated_container = (
        parsed.host == "postgres-test"
        and parsed.database == "uzcure_release_test"
        and os.environ.get("ENVIRONMENT") == "test"
    )
    assert parsed.host in {"localhost", "127.0.0.1"} or isolated_container, (
        "Mutating migration probe requires localhost or the isolated verifier database"
    )
    return PG_URL


@pytest.mark.skipif("postgresql" not in PG_URL, reason="Requires isolated PostgreSQL")
def test_a_held_table_fails_the_upgrade_in_seconds_instead_of_stalling_writers(monkeypatch):
    schema = f"v1130_{uuid.uuid4().hex[:10]}"
    engine = create_engine(_isolated_pg_url())
    try:
        with engine.begin() as setup:
            setup.execute(text(f"CREATE SCHEMA {schema}"))
            setup.execute(text(f"SET LOCAL search_path TO {schema}"))
            _seed(setup)
        with engine.connect() as holder, engine.connect() as migrating:
            holder.begin()
            holder.execute(text(f"SET LOCAL search_path TO {schema}"))
            # A writer's open transaction: ROW EXCLUSIVE conflicts with the lock.
            holder.execute(text("LOCK TABLE plan_generation_jobs IN ROW EXCLUSIVE MODE"))
            migrating.begin()
            migrating.execute(text(f"SET LOCAL search_path TO {schema}"))
            # Unbounded, the wait would end here as a statement timeout (57014).
            migrating.execute(text("SET LOCAL statement_timeout = '20s'"))
            started = time.monotonic()
            with pytest.raises(OperationalError) as refused:
                _load_migration(monkeypatch, migrating).upgrade()
            assert refused.value.orig.pgcode == "55P03", "not the lock timeout"
            assert time.monotonic() - started < 15
            migrating.rollback()
            holder.rollback()
    finally:
        with engine.begin() as teardown:
            teardown.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        engine.dispose()


@pytest.mark.skipif("postgresql" not in PG_URL, reason="Requires isolated PostgreSQL")
def test_the_collapse_keeps_one_active_job_per_patient_on_postgresql(monkeypatch):
    parsed = make_url(PG_URL)
    isolated_container = (
        parsed.host == "postgres-test"
        and parsed.database == "uzcure_release_test"
        and os.environ.get("ENVIRONMENT") == "test"
    )
    assert parsed.host in {"localhost", "127.0.0.1"} or isolated_container, (
        "Mutating migration probe requires localhost or the isolated verifier database"
    )
    schema = f"v1130_{uuid.uuid4().hex[:10]}"
    engine = create_engine(PG_URL)
    try:
        with engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            connection.execute(text(f"SET LOCAL search_path TO {schema}"))
            _seed(connection)
            _upgrade_twice_and_check(_load_migration(monkeypatch, connection), connection)
            # Old-code writers were held off from the collapse to the build.
            modes = connection.execute(
                text(
                    "SELECT mode FROM pg_locks WHERE pid = pg_backend_pid() "
                    "AND relation = 'plan_generation_jobs'::regclass"
                )
            ).scalars()
            assert "ShareRowExclusiveLock" in set(modes)
            # plan_generation_events.job_id is DEFERRABLE INITIALLY DEFERRED (v1150,
            # now declared by the model too): its checks are still pending in this
            # transaction, and PostgreSQL refuses to drop a table with pending
            # trigger events. Run them now, then drop.
            connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    finally:
        engine.dispose()
