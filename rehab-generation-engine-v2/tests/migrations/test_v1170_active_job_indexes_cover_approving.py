"""v1170 rebuilds the in-flight UNIQUE indexes over every active status (HX D c2/d1).

Upgrade and downgrade run on SQLite through alembic Operations, on the pre-v1170
shape (the v1033 and v1130 indexes over queued|running).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/v1170_active_job_indexes_cover_approving.py"
_OLD = "status IN ('queued', 'running')"


def _load(monkeypatch, connection):
    spec = importlib.util.spec_from_file_location("v1170", _PATH)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
    return migration


def _pre_v1170(connection):
    connection.execute(text(
        "CREATE TABLE plan_generation_jobs (id VARCHAR(36) PRIMARY KEY, doctor_id INTEGER, "
        "clinic_id INTEGER, patient_id INTEGER, request_hash VARCHAR(64), status VARCHAR(32))"
    ))
    connection.execute(text(
        "CREATE UNIQUE INDEX uq_plan_job_inflight_hash ON plan_generation_jobs "
        f"(doctor_id, clinic_id, request_hash) WHERE {_OLD}"
    ))
    connection.execute(text(
        "CREATE UNIQUE INDEX uq_plan_job_patient_single_flight ON plan_generation_jobs "
        f"(clinic_id, patient_id) WHERE {_OLD} AND patient_id IS NOT NULL"
    ))


def _insert(connection, job_id, status, *, patient=1, request="h"):
    connection.execute(text(
        "INSERT INTO plan_generation_jobs (id, doctor_id, clinic_id, patient_id, request_hash, status) "
        "VALUES (:id, 1, 1, :patient, :request, :status)"
    ), {"id": job_id, "patient": patient, "request": request, "status": status})


def _collides(connection, job_id, status, **kw) -> bool:
    try:
        with connection.begin_nested():
            _insert(connection, job_id, status, **kw)
    except IntegrityError:
        return True
    connection.execute(text("DELETE FROM plan_generation_jobs WHERE id = :id"), {"id": job_id})
    return False


@pytest.fixture
def connection():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        yield conn
    engine.dispose()


def test_upgrade_makes_an_approving_job_hold_its_request_and_patient_and_downgrade_restores(
    monkeypatch, connection
):
    _pre_v1170(connection)
    _insert(connection, "approving", "approving")
    # Before: the approval in flight protected nothing.
    assert not _collides(connection, "same-request", "queued")
    assert not _collides(connection, "same-patient", "queued", request="other")

    migration = _load(monkeypatch, connection)
    for _ in range(2):  # a second upgrade changes nothing
        migration.upgrade()
        assert _collides(connection, "same-request", "queued")
        assert _collides(connection, "same-patient", "queued", request="other")
        assert not _collides(connection, "no-patient", "queued", patient=None, request="other")
        assert not _collides(connection, "other-patient", "queued", patient=2, request="other")

    names = {ix["name"] for ix in inspect(connection).get_indexes("plan_generation_jobs")}
    assert {"uq_plan_job_inflight_hash", "uq_plan_job_patient_single_flight"} <= names

    migration.downgrade()
    assert not _collides(connection, "same-request", "queued")
    _insert(connection, "running", "running", request="r")
    assert _collides(connection, "same-request-running", "queued", request="r")


def test_upgrade_refuses_rows_that_already_break_the_new_guard(monkeypatch, connection):
    _pre_v1170(connection)
    _insert(connection, "approving", "approving")
    _insert(connection, "queued", "queued", request="other")  # same patient, allowed before
    with pytest.raises(RuntimeError, match="uq_plan_job_patient_single_flight"):
        _load(monkeypatch, connection).upgrade()
    statuses = dict(connection.execute(text("SELECT id, status FROM plan_generation_jobs")).all())
    assert statuses == {"approving": "approving", "queued": "queued"}, "no job changed silently"
