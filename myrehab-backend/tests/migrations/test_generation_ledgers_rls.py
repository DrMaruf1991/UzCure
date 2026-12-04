"""The five plan-generation tables are under row-level security (A-ISO-2).
The policy shape is proven as a NON-owner, non-superuser role, the same way
tests/migrations/test_rls_strict_fail_closed.py proves the clinic policy: a
superuser bypasses RLS and would prove nothing."""

from __future__ import annotations

import importlib.util
import os
import secrets
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

from app.db import rls

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
_V1132 = (
    Path(__file__).resolve().parents[2] / "alembic/versions/v1132_plan_generation_ledger_rls.py"
)
_TABLES = (
    "plan_generation_jobs",
    "plan_generation_calls",
    "plan_generation_events",
    "llm_usage_logs",
    "evidence_ledger",
)
_ROLE = "rls_job_probe_role"
# Generated per run: a throwaway local role, but never a password in source.
_PASSWORD = secrets.token_hex(16)
_pg_only = pytest.mark.skipif(
    "postgresql" not in TEST_URL,
    reason="row-level security is a Postgres feature; set TEST_DATABASE_URL",
)


def test_the_generation_ledgers_are_covered_by_row_level_security():
    covered = (
        set(rls.RLS_TABLES) | set(rls.RLS_PATIENT_SCOPED_TABLES) | set(rls.RLS_JOB_SCOPED_TABLES)
    )
    for table in _TABLES:
        assert table in covered, table
        assert table not in rls.RLS_DOCUMENTED_EXCEPTIONS, table


def _v1132():
    spec = importlib.util.spec_from_file_location("v1132_plan_generation_ledger_rls", _V1132)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_v1132_covers_exactly_the_five_generation_tables():
    """Caught whatever the rls_strict flag. On PostgreSQL a table dropped from
    v1132 hides behind the policy of the same name conftest applies first."""
    migration = _v1132()
    covered = migration.CLINIC_TABLES + migration.PATIENT_TABLES + migration.JOB_TABLES
    assert sorted(covered) == sorted(_TABLES)


def test_v1132_gives_legacy_usage_rows_their_jobs_clinic(monkeypatch):
    """Usage rows written before clinic_id was declared carry NULL
    (llm_usage_log.py), and the clinic policy hides a NULL-clinic row from every
    clinic, the patient's own erasure included. Each takes its job's clinic
    first; a row with no job stays platform spend."""
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE plan_generation_jobs (id VARCHAR(36) PRIMARY KEY, clinic_id INTEGER)"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE llm_usage_logs "
                "(id INTEGER PRIMARY KEY, job_id VARCHAR(36), clinic_id INTEGER)"
            )
        )
        connection.execute(
            text("INSERT INTO plan_generation_jobs VALUES ('job-a', 1), ('job-b', 2)")
        )
        connection.execute(
            text(
                "INSERT INTO llm_usage_logs (id, job_id, clinic_id) VALUES (1, 'job-a', NULL), "
                "(2, 'job-b', NULL), (3, 'job-a', 5), (4, NULL, NULL), (5, 'gone', NULL)"
            )
        )
        migration = _v1132()
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        clinics = dict(connection.execute(text("SELECT id, clinic_id FROM llm_usage_logs")).all())
    assert clinics == {1: 1, 2: 2, 3: 5, 4: None, 5: None}


@_pg_only
def test_the_test_schema_carries_a_policy_on_every_generation_ledger():
    from app.db.database import engine

    with engine.connect() as connection:
        policied = {
            row[0]
            for row in connection.execute(
                text("SELECT tablename FROM pg_policies WHERE schemaname = 'public'")
            )
        }
    assert set(_TABLES) <= policied, sorted(set(_TABLES) - policied)


def _require_role_admin(engine) -> None:
    with engine.connect() as c:
        may_create = c.execute(
            text("SELECT rolcreaterole OR rolsuper FROM pg_roles WHERE rolname = current_user")
        ).scalar()
    if not may_create:
        pytest.skip(
            "TEST_DATABASE_URL cannot CREATE ROLE; this file needs a privileged connection "
            "so it can assert through a NON-superuser role"
        )


def _fresh_probe_role(c) -> None:
    if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": _ROLE}).first():
        c.execute(text(f"DROP OWNED BY {_ROLE} CASCADE"))
    c.execute(text(f"DROP ROLE IF EXISTS {_ROLE}"))
    c.execute(text(f"CREATE ROLE {_ROLE} LOGIN PASSWORD '{_PASSWORD}' NOSUPERUSER NOBYPASSRLS"))
    c.execute(text(f"GRANT USAGE ON SCHEMA public TO {_ROLE}"))


def _drop_probe_role(c) -> None:
    c.execute(text(f"DROP OWNED BY {_ROLE} CASCADE"))
    c.execute(text(f"DROP ROLE IF EXISTS {_ROLE}"))


def _assert_rls_applies(probe) -> None:
    with probe.connect() as c:
        # A superuser or BYPASSRLS role ignores every policy and would prove nothing.
        assert (
            c.execute(
                text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
            ).scalar()
            is False
        )


@pytest.fixture
def job_probe():
    admin = create_engine(TEST_URL, future=True, isolation_level="AUTOCOMMIT")
    _require_role_admin(admin)
    with admin.connect() as c:
        _fresh_probe_role(c)
        c.execute(text("DROP TABLE IF EXISTS rls_job_ledger_probe, rls_job_probe CASCADE"))
        c.execute(text("CREATE TABLE rls_job_probe (id text primary key, clinic_id int not null)"))
        c.execute(
            text("CREATE TABLE rls_job_ledger_probe (id serial primary key, job_id text not null)")
        )
        c.execute(text("INSERT INTO rls_job_probe VALUES ('job-a', 1), ('job-b', 2)"))
        c.execute(
            text("INSERT INTO rls_job_ledger_probe (job_id) VALUES ('job-a'), ('job-a'), ('job-b')")
        )
        for table in ("rls_job_probe", "rls_job_ledger_probe"):
            c.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {_ROLE}"))
        c.execute(text(f"GRANT USAGE, SELECT ON SEQUENCE rls_job_ledger_probe_id_seq TO {_ROLE}"))
        statements = rls._policy_sql("rls_job_probe", strict=True) + rls._patient_scoped_policy_sql(
            "rls_job_ledger_probe",
            fk_column="job_id",
            parent_table="rls_job_probe",
            suffix=rls._JOB_SCOPED_POLICY_SUFFIX,
            strict=True,
        )
        for statement in statements:
            c.execute(text(statement))
    tail = TEST_URL.split("://", 1)[1].split("@", 1)[1]
    probe = create_engine(f"postgresql+psycopg2://{_ROLE}:{_PASSWORD}@{tail}", future=True)
    _assert_rls_applies(probe)
    yield probe
    probe.dispose()
    with admin.connect() as c:
        c.execute(text("DROP TABLE IF EXISTS rls_job_ledger_probe, rls_job_probe CASCADE"))
        _drop_probe_role(c)
    admin.dispose()


@pytest.fixture
def app_probe():
    """The test schema's REAL tables through the probe role and the application's
    own RLS listener: what a web request's session is allowed to see."""
    from sqlalchemy.orm import sessionmaker

    from app.db.database import engine
    from app.db.rls_session import install_rls_session_listener

    _require_role_admin(engine)
    with engine.begin() as c:
        _fresh_probe_role(c)
        c.execute(
            text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {_ROLE}")
        )
        c.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {_ROLE}"))
    probe = create_engine(engine.url.set(username=_ROLE, password=_PASSWORD), future=True)
    _assert_rls_applies(probe)
    factory = sessionmaker(bind=probe, expire_on_commit=False)
    install_rls_session_listener(factory)
    yield probe, factory
    probe.dispose()
    with engine.begin() as c:
        _drop_probe_role(c)


def _seed_as_owner(*statements: str) -> None:
    """Seed through the owner's connection; the bypass also covers a strict policy."""
    from app.db.database import engine

    with engine.begin() as c:
        c.execute(text("SET LOCAL app.bypass_rls = 'on'"))
        c.execute(
            text(
                "INSERT INTO clinics (id, name, slug, country, max_patients, max_doctors, "
                "is_active, plan_tier) VALUES (1, 'One', 'rls-one', 'UZ', 10, 10, true, "
                "'standard'), (2, 'Two', 'rls-two', 'UZ', 10, 10, true, 'standard')"
            )
        )
        for statement in statements:
            c.execute(text(statement))


def _all_rows(sql: str) -> list[tuple]:
    from app.db.database import engine

    with engine.begin() as c:
        c.execute(text("SET LOCAL app.bypass_rls = 'on'"))
        return [tuple(row) for row in c.execute(text(sql))]


@_pg_only
def test_a_patients_erasure_reaches_the_usage_rows_its_clinic_policy_hides(app_probe, monkeypatch):
    """P2-T10 review, Important 1: the erasure ran on the patient's own request
    session, whose clinic policy hides a clinic_id NULL usage row, and a DELETE
    skips a hidden row without error."""
    from types import SimpleNamespace

    from app.api.endpoints import gdpr
    from app.db import database, rls_session

    _, factory = app_probe
    _seed_as_owner(
        "INSERT INTO users (id, phone_verified, role, is_active, created_at, updated_at) "
        "VALUES (31, true, 'patient', true, NOW(), NOW())",
        "INSERT INTO patients (id, clinic_id, user_id, enrollment_status) "
        "VALUES (1, 1, 31, 'active'), (2, 2, NULL, 'active')",
        "INSERT INTO llm_usage_logs (provider, model, patient_id, clinic_id) "
        "VALUES ('openai', 'm', 1, NULL), ('openai', 'm', 1, 1), ('openai', 'm', 2, NULL)",
    )
    monkeypatch.setattr(database, "SessionLocal", factory)
    clinic = rls_session.set_current_clinic(1)
    scope = rls_session.set_web_scope(True)
    try:
        with factory() as db:
            gdpr.request_data_deletion(db=db, current_user=SimpleNamespace(id=31), clinic_id=1)
    finally:
        rls_session.reset_web_scope(scope)
        rls_session.reset_current_clinic(clinic)
    left = _all_rows("SELECT patient_id, clinic_id FROM llm_usage_logs")
    assert left == [(2, None)], "only the other patient's usage row survives"


def _count(engine, table: str, *, clinic=None, bypass=None) -> int:
    with engine.begin() as c:
        if clinic is not None:
            c.execute(text(f"SET LOCAL app.clinic_id = {int(clinic)}"))
        if bypass is not None:
            c.execute(text(f"SET LOCAL app.bypass_rls = '{bypass}'"))
        return c.execute(text(f"SELECT count(*) FROM {table}")).scalar()


def _write(engine, statement: str, *, clinic: int) -> None:
    with engine.begin() as c:
        c.execute(text(f"SET LOCAL app.clinic_id = {int(clinic)}"))
        c.execute(text(statement))


def _assert_refused_by_the_policy(engine, statement: str, *, clinic: int) -> None:
    from psycopg2 import errors as pg_errors

    with pytest.raises(Exception) as refused:
        _write(engine, statement, clinic=clinic)
    # 42501 is also what a missing GRANT raises; the message names the policy.
    assert isinstance(refused.value.orig, pg_errors.InsufficientPrivilege), statement
    assert "row-level security" in str(refused.value.orig), statement


@_pg_only
def test_a_job_ledger_row_is_visible_only_in_its_jobs_clinic(job_probe):
    assert _count(job_probe, "rls_job_ledger_probe", clinic=1) == 2
    assert _count(job_probe, "rls_job_ledger_probe", clinic=2) == 1
    assert _count(job_probe, "rls_job_ledger_probe") == 0, "strict: no tenant context sees nothing"
    assert _count(job_probe, "rls_job_ledger_probe", bypass="on") == 3


@_pg_only
def test_a_job_ledger_row_cannot_be_written_for_another_clinics_job(job_probe):
    # Positive control: the same grants and session write the clinic's own job.
    _write(job_probe, "INSERT INTO rls_job_ledger_probe (job_id) VALUES ('job-a')", clinic=1)
    _assert_refused_by_the_policy(
        job_probe, "INSERT INTO rls_job_ledger_probe (job_id) VALUES ('job-b')", clinic=1
    )


def test_v1132_gives_up_on_a_lock_after_five_seconds(monkeypatch):
    """One long transaction on a hot table fails the migration rather than
    queueing every reader behind its ALTER TABLE (P2-T10 review, Minor 5)."""
    from types import SimpleNamespace

    ran: list[str] = []
    bind = SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql"), execute=lambda s: ran.append(str(s))
    )
    migration = _v1132()
    monkeypatch.setattr(migration, "op", SimpleNamespace(get_bind=lambda: bind))
    migration.upgrade()
    assert ran[0] == "SET LOCAL lock_timeout = '5s'"
    assert any(statement.startswith("ALTER TABLE") for statement in ran[1:])


@pytest.fixture
def strict_v1132(monkeypatch):
    """v1132's own statements, generated strict, on the test schema's real tables.
    The schema outlives the test, so the flag's own variant is put back after."""
    from app.db.database import engine

    migration = _v1132()
    as_flagged = rls.strict_rls_enabled
    monkeypatch.setattr(rls, "strict_rls_enabled", lambda: True)
    with engine.begin() as c:
        for statement in migration._statements():
            c.execute(text(statement))
    yield
    monkeypatch.setattr(rls, "strict_rls_enabled", as_flagged)
    with engine.begin() as c:
        for statement in migration._statements():
            c.execute(text(statement))


_JOB_COLUMNS = "(id, doctor_id, clinic_id, request_payload, request_hash, status, edit_count)"
_LEDGER_COLUMNS = (
    "(plan_id, patient_id, guideline_pack_ids, safety_rules_fired, drug_verification, "
    "is_fully_compliant, plan_hash, ledger_signature)"
)
_EVENT_COLUMNS = "(job_id, from_state, to_state, event_type)"


def _ledger(n: int, patient_id: int) -> str:
    return f"('00000000-0000-0000-0000-00000000000{n}', {patient_id}, '{{}}', '{{}}', '{{}}', true, 'h', 's')"


@_pg_only
def test_v1132s_own_policies_isolate_the_real_tables(app_probe, strict_v1132):
    """P2-T10 review, Minor 3: the policies v1132 itself creates, on the real
    tables, read and written as the NOSUPERUSER NOBYPASSRLS probe role."""
    probe, _ = app_probe
    _seed_as_owner(
        "INSERT INTO patients (id, clinic_id, enrollment_status) "
        "VALUES (1, 1, 'active'), (2, 2, 'active')",
        f"INSERT INTO plan_generation_jobs {_JOB_COLUMNS} VALUES "
        "('job-1', 7, 1, 'x', 'h1', 'succeeded', 0), ('job-2', 8, 2, 'x', 'h2', 'succeeded', 0)",
        "INSERT INTO llm_usage_logs (provider, model, clinic_id) "
        "VALUES ('openai', 'm', 1), ('openai', 'm', 2), ('openai', 'm', NULL)",
        f"INSERT INTO evidence_ledger {_LEDGER_COLUMNS} VALUES {_ledger(1, 1)}, {_ledger(2, 2)}",
        f"INSERT INTO plan_generation_events {_EVENT_COLUMNS} VALUES "
        "('job-1', 'queued', 'running', 'claimed'), ('job-2', 'queued', 'running', 'claimed')",
    )
    for table, everyone in (
        ("plan_generation_jobs", 2),
        ("llm_usage_logs", 3),
        ("evidence_ledger", 2),
        ("plan_generation_events", 2),
    ):
        assert _count(probe, table, clinic=1) == 1, table
        assert _count(probe, table) == 0, f"{table}: strict, no tenant context sees nothing"
        assert _count(probe, table, bypass="on") == everyone, table  # positive control

    for own, foreign in (
        (
            f"INSERT INTO plan_generation_jobs {_JOB_COLUMNS} "
            "VALUES ('own', 7, 1, 'x', 'h3', 'succeeded', 0)",
            f"INSERT INTO plan_generation_jobs {_JOB_COLUMNS} "
            "VALUES ('foreign', 7, 2, 'x', 'h4', 'succeeded', 0)",
        ),
        (
            "INSERT INTO llm_usage_logs (provider, model, clinic_id) VALUES ('openai', 'm', 1)",
            "INSERT INTO llm_usage_logs (provider, model, clinic_id) VALUES ('openai', 'm', 2)",
        ),
        (
            f"INSERT INTO evidence_ledger {_LEDGER_COLUMNS} VALUES {_ledger(3, 1)}",
            f"INSERT INTO evidence_ledger {_LEDGER_COLUMNS} VALUES {_ledger(4, 2)}",
        ),
        (
            f"INSERT INTO plan_generation_events {_EVENT_COLUMNS} "
            "VALUES ('job-1', 'running', 'succeeded', 'completed')",
            f"INSERT INTO plan_generation_events {_EVENT_COLUMNS} "
            "VALUES ('job-2', 'running', 'succeeded', 'completed')",
        ),
    ):
        _write(probe, own, clinic=1)  # positive control
        _assert_refused_by_the_policy(probe, foreign, clinic=1)
    # A platform row is no clinic's: a web request cannot write one, which is why
    # _record_subtask_usage writes as a system session.
    _assert_refused_by_the_policy(
        probe,
        "INSERT INTO llm_usage_logs (provider, model, clinic_id) VALUES ('openai', 'm', NULL)",
        clinic=1,
    )
