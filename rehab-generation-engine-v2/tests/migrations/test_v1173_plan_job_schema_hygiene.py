"""DB-4, DB-5, DD-5, E4-4, E4-5: the job tables state their own rules.

* DB-4: five modules write plan_generation_jobs.status and nothing refused a
  value outside the nine the product knows.
* DD-5: the live foreign keys lived only in migrations; doctor_id is NOT NULL
  with an ON DELETE SET NULL key, so deleting a doctor with jobs failed on a
  NOT NULL violation.
* DB-5: two engine indexes duplicated the leading column of a composite.
* E4-4: the runtime roles could write alembic_version.
* E4-5: create_all built native enum types no column uses.

SQLite here (FK enforcement switched on where the key is the subject); the
constraint/key DDL of v1173 is PostgreSQL-only ("PG gate pending").
"""

from __future__ import annotations

import importlib.util
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError

import app.models  # noqa: F401
from app.db.database import Base
from app.models.plan_generation_call import PlanGenerationCall
from app.models import plan_generation_job
from app.models.plan_generation_job import PlanGenerationJob
from tests.fixture_schema import create_tables

# The nine statuses the product knows (api JobStatusFilter).
JOB_STATUSES = (
    "queued", "running", "succeeded", "failed", "cancelled",
    "needs_clinician_input", "approving", "approved", "rejected",
)

_ROOT = Path(__file__).resolve().parents[2]
_PATH = _ROOT / "alembic/versions/v1173_plan_job_schema_hygiene.py"


def _load(monkeypatch=None, connection=None):
    spec = importlib.util.spec_from_file_location("v1173", _PATH)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    if monkeypatch is not None:
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
    return migration


@pytest.fixture
def fk_engine():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    with engine.begin() as conn:
        for table in ("users", "clinics", "patients", "rehab_plans", "clinical_documents",
                      "plan_generation_episodes"):
            conn.execute(text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO users (id) VALUES (1)"))
        conn.execute(text("INSERT INTO clinics (id) VALUES (1)"))
        conn.execute(text("INSERT INTO patients (id) VALUES (1)"))
        create_tables(conn, PlanGenerationJob)
    yield engine
    engine.dispose()


def _job(conn, job_id: str, status: str = "queued", patient_id: int | None = 1) -> None:
    conn.execute(PlanGenerationJob.__table__.insert().values(
        id=job_id, doctor_id=1, clinic_id=1, patient_id=patient_id, status=status,
        request_payload="{}", request_hash=job_id, created_at=datetime.now(timezone.utc),
        attempt_count=0, edit_count=0,
    ))


def test_db4_a_status_outside_the_known_nine_is_refused_by_the_database(fk_engine):
    with fk_engine.begin() as conn:
        for status in JOB_STATUSES:
            _job(conn, f"ok-{status}", status, patient_id=None)
    with pytest.raises(IntegrityError):
        with fk_engine.begin() as conn:
            _job(conn, "typo", "suceeded", patient_id=None)
    assert set(plan_generation_job.JOB_STATUSES) == set(JOB_STATUSES)
    assert set(_load().JOB_STATUSES) == set(JOB_STATUSES), "migration and model disagree"


def test_dd5_deleting_a_doctor_with_jobs_is_refused_by_the_key_not_a_not_null_crash(fk_engine):
    with fk_engine.begin() as conn:
        _job(conn, "authored")
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        with fk_engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE id = 1"))
    with fk_engine.begin() as conn:
        assert conn.execute(text("SELECT doctor_id FROM plan_generation_jobs")).scalar() == 1


def test_dd5_the_model_declares_every_live_key_with_its_live_action():
    keys = {
        fk.parent.name: (fk.column.table.name, (fk.ondelete or "").upper())
        for fk in PlanGenerationJob.__table__.foreign_keys
    }
    assert keys == {
        "doctor_id": ("users", "RESTRICT"),
        "clinic_id": ("clinics", "CASCADE"),
        "patient_id": ("patients", "CASCADE"),
        "plan_id": ("rehab_plans", "SET NULL"),
        "approved_by_id": ("users", "SET NULL"),
        "document_id": ("clinical_documents", "SET NULL"),
        "episode_id": ("plan_generation_episodes", "SET NULL"),
    }
    for table in Base.metadata.sorted_tables:
        if not table.name.startswith("plan_generation"):
            continue
        for fk in table.foreign_keys:
            assert not ((fk.ondelete or "").upper() == "SET NULL" and not fk.parent.nullable), (
                f"{table.name}.{fk.parent.name} is NOT NULL with ON DELETE SET NULL"
            )


def test_dd5_the_inbox_index_is_declared_in_its_live_order():
    index = next(i for i in PlanGenerationJob.__table__.indexes
                 if i.name == "ix_plan_jobs_doctor_clinic_status_created_id")
    assert [str(e) for e in index.expressions][-2:] == ["created_at DESC", "id DESC"]


def test_db5_no_engine_index_repeats_the_leading_column_of_a_composite():
    for table in (PlanGenerationJob.__table__, PlanGenerationCall.__table__):
        # A partial index covers only its predicate's rows: it never replaces a
        # plain index on its leading column.
        full = [
            tuple(c.name for c in i.columns) for i in table.indexes
            if i.dialect_options["postgresql"]["where"] is None
        ]
        singles = [tuple(c.name for c in i.columns) for i in table.indexes if len(i.columns) == 1]
        for single in singles:
            covering = [c for c in full if len(c) > 1 and c[0] == single[0]]
            assert not covering, f"{table.name}{single} is a prefix of {covering}"


def test_db5_upgrade_drops_the_redundant_indexes_and_downgrade_restores_them(monkeypatch):
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE plan_generation_jobs (id VARCHAR PRIMARY KEY, doctor_id INTEGER)"))
            conn.execute(text("CREATE TABLE plan_generation_calls (id INTEGER PRIMARY KEY, job_id VARCHAR)"))
            conn.execute(text(
                "CREATE TABLE evidence_cache (id INTEGER PRIMARY KEY, lookup_key VARCHAR, condition VARCHAR)"
            ))
            conn.execute(text("CREATE TABLE llm_usage_logs (id INTEGER PRIMARY KEY, patient_id INTEGER)"))
            migration = _load(monkeypatch, conn)
            migration.downgrade()  # the pre-v1173 indexes
            names = lambda t: {i["name"] for i in inspect(conn).get_indexes(t)}  # noqa: E731
            assert "ix_plan_generation_jobs_doctor_id" in names("plan_generation_jobs")
            for _ in range(2):
                migration.upgrade()
                assert not names("plan_generation_jobs") and not names("plan_generation_calls")
                assert not names("evidence_cache")
                # DD-12: the per-patient erasure delete has its index.
                assert names("llm_usage_logs") == {"ix_llm_usage_logs_patient_id"}
            migration.downgrade()
            assert names("evidence_cache") == {"ix_ec_lookup", "ix_ec_condition"}
            assert names("plan_generation_calls") == {"ix_plan_generation_calls_job_id"}
    finally:
        engine.dispose()


def test_e44_every_migration_withdraws_runtime_writes_on_the_version_table():
    from app.db import migration_privileges

    ran: list[str] = []
    pg = types.SimpleNamespace(
        dialect=types.SimpleNamespace(name="postgresql"),
        execute=lambda clause, *a: ran.append(str(clause)),
    )
    assert migration_privileges.revoke_runtime_writes_on_version_table(pg) is True
    assert "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON alembic_version" in ran[0]
    assert "g.grantee <> current_user" in ran[0]
    env = (_ROOT / "alembic/env.py").read_text(encoding="utf-8")
    create = env.index("CREATE TABLE IF NOT EXISTS alembic_version")
    assert env.index("revoke_runtime_writes_on_version_table(connection)") > create
    assert migration_privileges.revoke_runtime_writes_on_version_table(
        types.SimpleNamespace(dialect=types.SimpleNamespace(name="sqlite"))
    ) is False


def test_e45_no_model_declares_a_native_enum_type():
    native = [
        f"{t.name}.{c.name}"
        for t in Base.metadata.sorted_tables
        for c in t.columns
        if isinstance(c.type, sa.Enum) and c.type.native_enum
    ]
    assert not native, f"create_all builds enum types the live varchar columns never use: {native}"
