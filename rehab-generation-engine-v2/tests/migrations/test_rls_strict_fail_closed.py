"""The clinic-isolation policy must be able to fail CLOSED.

AUD-009. The shipped policy is allow-when-unset:

    NULLIF(current_setting('app.clinic_id', true),'') IS NULL
      OR clinic_id = NULLIF(current_setting('app.clinic_id', true),'')::int

A query that reaches the database without app.clinic_id set sees EVERY clinic.
The web layer always sets it and the app role is non-superuser, so this is
defense-in-depth rather than a known live exploit — but "no query path will ever
skip the listener" is not an invariant anything enforces, and the failure mode is
total cross-tenant visibility in a clinical system.

docs/RLS_FAIL_CLOSED_HARDENING.md proved the strict policy by hand on live
Postgres and rolled it back. Nothing in the suite held the result, so the proof
expired the moment the script stopped running.

These tests execute BOTH policies against a real Postgres, on a throwaway table,
as the same non-superuser path the application uses. They assert the permissive
policy's fail-open behaviour as well as the strict policy's fail-closed
behaviour, because a change that broke tenant scoping in the other direction
would otherwise look like success.

Postgres-only by necessity: SQLite has no row-level security, so a SQLite run
proves nothing about a policy.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text

from app.db.rls import _patient_scoped_policy_sql, _policy_sql

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    "postgresql" not in TEST_URL,
    reason="row-level security is a Postgres feature; set TEST_DATABASE_URL",
)


_APP_ROLE = "rls_strict_probe_role"
_APP_PW = "rls_strict_probe_pw"


# The probe tables and policies live in a throwaway database (tests/conftest.py
# pg_scratch_database), never in the shared migrated one: a probe table created
# in public, and the guard installer run over every public policy, are changes to
# the schema the rest of the suite runs on.
_URL = {"value": ""}


def _url() -> str:
    return _URL["value"]


@pytest.fixture(scope="module", autouse=True)
def _probes_live_in_a_scratch_database(pg_scratch_database):
    _URL["value"] = pg_scratch_database
    yield


def _role_url() -> str:
    """TEST_DATABASE_URL rewritten to connect as the probe role."""
    tail = _url().split("://", 1)[1].split("@", 1)[1]
    return f"postgresql+psycopg2://{_APP_ROLE}:{_APP_PW}@{tail}"


@pytest.fixture
def pg():
    """A probe table, and a connection that row-level security actually applies to.

    The assertions run as a dedicated NON-SUPERUSER role, because a superuser
    bypasses RLS entirely — FORCE ROW LEVEL SECURITY closes the table-owner hole,
    and nothing closes the superuser one. Connecting with whatever
    TEST_DATABASE_URL happens to provide made this file's result depend on how
    the suite was invoked: 7 passed as a non-superuser, 6 failed as a superuser,
    and a variant that happened to pass as a superuser would have certified a
    tenant policy while measuring a connection that ignores policies.
    """
    admin = create_engine(_url(), future=True, isolation_level="AUTOCOMMIT")
    # Creating the probe role needs a privileged connection. Say so plainly
    # rather than surfacing seven InsufficientPrivilege errors: without a role
    # that RLS applies to, this file cannot prove anything, and pretending
    # otherwise is exactly the failure mode it exists to prevent.
    try:
        with admin.connect() as c:
            c.execute(text("SELECT 1"))
            may_create = c.execute(
                text("SELECT rolcreaterole OR rolsuper FROM pg_roles WHERE rolname = current_user")
            ).scalar()
    except Exception as exc:
        pytest.skip(f"cannot reach the test database: {exc}")
    if not may_create:
        pytest.skip(
            "TEST_DATABASE_URL cannot CREATE ROLE; this file needs a privileged "
            "connection so it can run its assertions through a NON-superuser role "
            "(a superuser bypasses row-level security and would prove nothing)"
        )

    with admin.connect() as c:
        c.execute(text(f"DROP OWNED BY {_APP_ROLE} CASCADE")) if c.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": _APP_ROLE}
        ).first() else None
        c.execute(text(f"DROP ROLE IF EXISTS {_APP_ROLE}"))
        c.execute(text(f"CREATE ROLE {_APP_ROLE} LOGIN PASSWORD '{_APP_PW}' NOSUPERUSER"))
        c.execute(text(f"GRANT USAGE ON SCHEMA public TO {_APP_ROLE}"))

    with admin.connect() as c:
        c.execute(text("DROP TABLE IF EXISTS rls_probe CASCADE"))
        c.execute(text("CREATE TABLE rls_probe (id serial primary key, clinic_id int not null)"))
        c.execute(text("INSERT INTO rls_probe (clinic_id) VALUES (1), (1), (2)"))
        c.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON rls_probe TO {_APP_ROLE}"))
        c.execute(text(f"GRANT USAGE, SELECT ON SEQUENCE rls_probe_id_seq TO {_APP_ROLE}"))

    engine = create_engine(_role_url(), future=True)
    # Fail loudly rather than silently measuring a connection RLS does not apply
    # to. A skip here would look like coverage; it is not.
    with engine.connect() as c:
        is_super = c.execute(
            text("SELECT usesuper FROM pg_user WHERE usename = current_user")
        ).scalar()
    assert is_super is False, "probe role must not be a superuser or RLS proves nothing"

    yield engine

    engine.dispose()
    with admin.connect() as c:
        c.execute(text("DROP TABLE IF EXISTS rls_probe CASCADE"))
        c.execute(text(f"DROP OWNED BY {_APP_ROLE} CASCADE"))
        c.execute(text(f"DROP ROLE IF EXISTS {_APP_ROLE}"))
    admin.dispose()


@pytest.fixture
def pg_admin():
    """Admin connection, for DDL the probe role is not allowed to perform."""
    engine = create_engine(_url(), future=True)
    yield engine
    engine.dispose()


def _apply(_engine, statements):
    """Apply policy DDL as the table owner.

    The probe role deliberately cannot ALTER TABLE — it exists to be SUBJECT to
    the policy, not to define it, which is exactly the production shape.
    """
    admin = create_engine(_url(), future=True)
    try:
        with admin.begin() as c:
            for s in statements:
                c.execute(text(s))
    finally:
        admin.dispose()


def _count(engine, *, clinic=None, bypass=None):
    """Rows visible under a fresh transaction with the given GUCs."""
    with engine.begin() as c:
        if clinic is not None:
            c.execute(text(f"SET LOCAL app.clinic_id = {int(clinic)}"))
        if bypass is not None:
            c.execute(text(f"SET LOCAL app.bypass_rls = '{bypass}'"))
        return c.execute(text("SELECT count(*) FROM rls_probe")).scalar()


def test_permissive_policy_fails_open_when_context_is_unset(pg):
    """The behaviour being fixed, pinned so the fix is measured against it."""
    _apply(pg, _policy_sql("rls_probe", strict=False))
    assert _count(pg) == 3, "permissive policy should show every clinic when unset"
    assert _count(pg, clinic=1) == 2
    assert _count(pg, clinic=2) == 1


def test_strict_policy_fails_closed_when_context_is_unset(pg):
    """The point of the change: a missing tenant context denies instead of
    revealing every clinic."""
    _apply(pg, _policy_sql("rls_probe", strict=True))
    assert _count(pg) == 0, "strict policy must show nothing without a tenant context"


def test_strict_policy_still_scopes_correctly(pg):
    """Fail-closed must not mean fail-always. Scoped reads still work, or the
    policy would be safe and useless."""
    _apply(pg, _policy_sql("rls_probe", strict=True))
    assert _count(pg, clinic=1) == 2
    assert _count(pg, clinic=2) == 1


def test_strict_policy_honours_an_explicit_trusted_bypass(pg):
    """Schedulers, seeds and platform admins legitimately span clinics. They say
    so explicitly instead of being indistinguishable from a bug."""
    _apply(pg, _policy_sql("rls_probe", strict=True))
    assert _count(pg, bypass="on") == 3
    # ... and only that exact value opts out.
    assert _count(pg, bypass="off") == 0
    assert _count(pg, bypass="true") == 0


def test_strict_policy_blocks_cross_tenant_writes(pg):
    """WITH CHECK, not just USING: a scoped session must not be able to insert a
    row belonging to another clinic."""
    _apply(pg, _policy_sql("rls_probe", strict=True))
    from psycopg2 import errors as pg_errors

    # Asserted on the error CLASS, not the message. Postgres localises its error
    # text, and this server reports the violation in Russian -- an English
    # substring check passes or fails depending on the server locale, which is
    # not what this test is about.
    with pytest.raises(Exception) as exc:
        with pg.begin() as c:
            c.execute(text("SET LOCAL app.clinic_id = 1"))
            c.execute(text("INSERT INTO rls_probe (clinic_id) VALUES (2)"))
    assert isinstance(exc.value.orig, pg_errors.InsufficientPrivilege), (
        f"expected an RLS policy violation, got {type(exc.value.orig).__name__}"
    )


def test_patient_scoped_strict_policy_also_fails_closed(pg):
    """The patient-scoped tables use a different predicate (a subquery through
    the parent), so it needs its own proof rather than an assumption."""
    engine = pg
    admin = create_engine(_url(), future=True)
    with admin.begin() as c:
        c.execute(text("DROP TABLE IF EXISTS rls_child CASCADE"))
        c.execute(
            text("CREATE TABLE rls_child (id serial primary key, patient_id int not null)")
        )
        c.execute(text("INSERT INTO rls_child (patient_id) VALUES (1), (2), (3)"))
        c.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON rls_child TO {_APP_ROLE}"))
    try:
        _apply(
            engine,
            _patient_scoped_policy_sql(
                "rls_child",
                fk_column="patient_id",
                parent_table="rls_probe",
                parent_pk="id",
                strict=True,
            ),
        )
        with engine.begin() as c:
            assert c.execute(text("SELECT count(*) FROM rls_child")).scalar() == 0
        with engine.begin() as c:
            c.execute(text("SET LOCAL app.bypass_rls = 'on'"))
            assert c.execute(text("SELECT count(*) FROM rls_child")).scalar() == 3
    finally:
        with admin.begin() as c:
            c.execute(text("DROP TABLE IF EXISTS rls_child CASCADE"))
        admin.dispose()


def test_default_generated_sql_is_still_permissive(pg):
    """The flag defaults OFF, so merging this changes nothing in production.

    Asserted on the generated SQL rather than on behaviour, because that is the
    thing that would silently switch a live tenant policy.
    """
    sql = " ".join(_policy_sql("rls_probe"))
    assert "app.bypass_rls" not in sql, "strict policy is generated by default"
    assert "IS NULL OR" in sql, "expected the permissive allow-when-unset predicate"


def test_api_context_guard_closes_missing_context_without_changing_other_roles(pg):
    from app.db.rls_context_guard import context_guard_sql
    from sqlalchemy.dialects.postgresql import dialect

    _apply(pg, _policy_sql("rls_probe", strict=False))
    assert _count(pg) == 3  # actual original failure
    _apply(pg, context_guard_sql("rls_probe", _APP_ROLE, quote=dialect().identifier_preparer.quote))
    assert _count(pg) == 0
    assert _count(pg, bypass="off") == 0
    assert _count(pg, clinic=1) == 2
    assert _count(pg, clinic=2) == 1
    assert _count(pg, bypass="on") == 3
    # The guard must constrain writes as well as visibility.
    with pytest.raises(Exception) as exc:
        with pg.begin() as c:
            c.execute(text("INSERT INTO rls_probe (clinic_id) VALUES (1)"))
    from psycopg2 import errors
    assert isinstance(exc.value.orig, errors.InsufficientPrivilege)
    # A separate, unprivileged mobile principal retains its existing policy.
    admin = create_engine(_url(), future=True)
    try:
        with admin.begin() as c:
            c.execute(text("CREATE ROLE rls_mobile_control NOSUPERUSER"))
            c.execute(text("GRANT SELECT ON rls_probe TO rls_mobile_control"))
            c.execute(text("SET LOCAL ROLE rls_mobile_control"))
            assert c.execute(text("SELECT count(*) FROM rls_probe")).scalar() == 3
            c.execute(text("RESET ROLE"))
            c.execute(text("DROP OWNED BY rls_mobile_control"))
            c.execute(text("DROP ROLE rls_mobile_control"))
    finally:
        admin.dispose()


def test_api_guard_installer_is_idempotent_and_reversible(pg, monkeypatch):
    from app.db.rls_context_guard import apply_api_context_guards

    monkeypatch.setenv("APP_DATABASE_URL", _role_url())
    monkeypatch.setenv("API_DATABASE_CONTEXT_GUARD", "true")
    _apply(pg, _policy_sql("rls_probe", strict=False))
    admin = create_engine(_url(), future=True)
    try:
        for _ in range(2):
            with admin.begin() as c:
                assert "rls_probe" in apply_api_context_guards(c)
            assert _count(pg) == 0
            assert _count(pg, clinic=1) == 2
        with admin.begin() as c:
            apply_api_context_guards(c, drop=True)
        assert _count(pg) == 3
    finally:
        admin.dispose()
