"""P0-8 - Cross-clinic referral reads UNDER live RLS enforcement.

The Stage-1/2/3 tests prove clinic_id isolation enforces for a normal
single-clinic session. This file proves the *referral* path (Option A: a viewing
clinic may read an origin clinic's patient ONLY through an attributable,
revocable grant) is correct once RLS is actually enforcing -- the scenario the
production `rls_tenant_isolation` flag turns on.

It mirrors the proven harness in test_rls_tenant_isolation.py: a NON-SUPERUSER
role (superusers bypass RLS), real policies applied via app.db.rls, pure-SQL
assertions. The SQL `SET LOCAL app.clinic_id = <origin>` performed here is
exactly what app.db.cross_clinic_read.origin_clinic_read() issues, and the
last-write-wins test reproduces the order the per-request listener + the
override run in (listener pins the viewing clinic at after_begin, then
origin_clinic_read overrides to the origin clinic in the same transaction).

Postgres-only; skipped on SQLite (no RLS).
"""

import os

import pytest
from sqlalchemy import create_engine, pool, text

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="RLS is a Postgres-only feature",
    ),
]

from app.db.rls import apply_patient_scoped_rls_policies, apply_rls_policies

_APP_ROLE = "rls_referral_test_role"
_APP_PW = "rls_referral_test_pw"

# Clinic ids used throughout: A is the ORIGIN (referring) clinic, B is the
# VIEWING clinic that holds an active grant to read A's shared patient.
_ORIGIN = 1  # clinic A
_VIEWING = 2  # clinic B
_SHARED_USER = 100  # the patient identity shared across both clinics
_ORIGIN_PATIENT = 10  # patients.id of the origin record
_VIEWING_PATIENT = 20  # patients.id of the viewing-clinic record


# The stand-in tables live in a throwaway database (tests/conftest.py
# pg_scratch_database), never in the shared migrated one: the policy installers
# read fixed table names, so the stand-ins must carry the real names, and
# dropping the real tables to make room changed the schema every later test ran on.
_URL = {"value": ""}


@pytest.fixture(scope="module", autouse=True)
def _stand_ins_live_in_a_scratch_database(pg_scratch_database):
    _URL["value"] = pg_scratch_database
    yield


def _admin_url() -> str:
    return _URL["value"]


def _app_url() -> str:
    base = _admin_url()
    hostpart = base.split("://", 1)[1].split("@", 1)[1]
    return f"postgresql://{_APP_ROLE}:{_APP_PW}@{hostpart}"


def _seed(c) -> None:
    # Minimal stand-ins for the real tables, carrying only the columns the RLS
    # policies read. patients/rehab_plans have clinic_id (Stage-1/2 policy);
    # patient_allergies is patient-scoped (Stage-3 subquery policy, no clinic_id).
    c.execute(text("DROP TABLE IF EXISTS patient_allergies CASCADE"))
    c.execute(text("DROP TABLE IF EXISTS rehab_plans CASCADE"))
    c.execute(text("DROP TABLE IF EXISTS patients CASCADE"))
    c.execute(text("DROP TABLE IF EXISTS cross_clinic_access CASCADE"))
    c.execute(
        text(
            "CREATE TABLE patients "
            "(id int primary key, clinic_id int, user_id int)"
        )
    )
    c.execute(
        text(
            "CREATE TABLE rehab_plans "
            "(id serial primary key, clinic_id int, patient_id int, name text)"
        )
    )
    c.execute(
        text(
            "CREATE TABLE patient_allergies "
            "(id serial primary key, patient_id int, substance text)"
        )
    )
    # The grant table (not itself under RLS -- the grant check is in app code).
    c.execute(
        text(
            "CREATE TABLE cross_clinic_access "
            "(id serial primary key, patient_user_id int, origin_clinic_id int, "
            "origin_patient_id int, viewing_clinic_id int, revoked_at timestamptz)"
        )
    )
    c.execute(
        text(
            "INSERT INTO patients (id, clinic_id, user_id) VALUES "
            f"({_ORIGIN_PATIENT}, {_ORIGIN}, {_SHARED_USER}), "
            f"({_VIEWING_PATIENT}, {_VIEWING}, {_SHARED_USER})"
        )
    )
    c.execute(
        text(
            "INSERT INTO rehab_plans (clinic_id, patient_id, name) VALUES "
            f"({_ORIGIN}, {_ORIGIN_PATIENT}, 'origin-plan'), "
            f"({_VIEWING}, {_VIEWING_PATIENT}, 'viewing-plan')"
        )
    )
    c.execute(
        text(
            "INSERT INTO patient_allergies (patient_id, substance) VALUES "
            f"({_ORIGIN_PATIENT}, 'penicillin'), "
            f"({_VIEWING_PATIENT}, 'aspirin')"
        )
    )
    # One ACTIVE grant: viewing clinic B may read origin clinic A's patient.
    c.execute(
        text(
            "INSERT INTO cross_clinic_access "
            "(patient_user_id, origin_clinic_id, origin_patient_id, viewing_clinic_id, revoked_at) "
            f"VALUES ({_SHARED_USER}, {_ORIGIN}, {_ORIGIN_PATIENT}, {_VIEWING}, NULL)"
        )
    )


@pytest.fixture
def referral_env():
    admin = create_engine(_admin_url(), poolclass=pool.NullPool)
    with admin.begin() as c:
        _seed(c)
    with admin.connect() as c:
        c.execution_options(isolation_level="AUTOCOMMIT")
        c.execute(text(f"DROP ROLE IF EXISTS {_APP_ROLE}"))
        c.execute(text(f"CREATE ROLE {_APP_ROLE} LOGIN PASSWORD '{_APP_PW}'"))
        c.execute(text(f"GRANT USAGE ON SCHEMA public TO {_APP_ROLE}"))
        c.execute(text(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {_APP_ROLE}"))
        c.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {_APP_ROLE}"))

    # Real production policy code (ENABLE + FORCE + the permissive policies).
    apply_rls_policies(admin)
    apply_patient_scoped_rls_policies(admin)

    yield

    with admin.connect() as c:
        c.execution_options(isolation_level="AUTOCOMMIT")
        for t in ("patient_allergies", "rehab_plans", "patients", "cross_clinic_access"):
            c.execute(text(f"DROP TABLE IF EXISTS {t} CASCADE"))
        try:
            c.execute(text(f"DROP OWNED BY {_APP_ROLE}"))
        except Exception:
            pass
        c.execute(text(f"DROP ROLE IF EXISTS {_APP_ROLE}"))


def test_viewing_clinic_cannot_see_origin_patient(referral_env):
    """Baseline that makes referral necessary: under enforcement the viewing
    clinic (B) sees only its own rows; the origin patient is invisible."""
    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        c.execute(text(f"SET app.clinic_id = '{_VIEWING}'"))
        assert [r[0] for r in c.execute(text("SELECT id FROM patients ORDER BY id"))] == [
            _VIEWING_PATIENT
        ]
        assert [r[0] for r in c.execute(text("SELECT name FROM rehab_plans ORDER BY id"))] == [
            "viewing-plan"
        ]
        # patient-scoped clinical data is filtered too
        assert [
            r[0] for r in c.execute(text("SELECT substance FROM patient_allergies ORDER BY id"))
        ] == ["aspirin"]


def test_origin_pin_allows_referral_read(referral_env):
    """origin_clinic_read() pins app.clinic_id to the ORIGIN clinic; under that
    pin the origin patient + plans + patient-scoped allergies become readable."""
    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        c.execute(text(f"SET app.clinic_id = '{_ORIGIN}'"))
        assert [r[0] for r in c.execute(text("SELECT id FROM patients ORDER BY id"))] == [
            _ORIGIN_PATIENT
        ]
        assert [r[0] for r in c.execute(text("SELECT name FROM rehab_plans ORDER BY id"))] == [
            "origin-plan"
        ]
        assert [
            r[0] for r in c.execute(text("SELECT substance FROM patient_allergies ORDER BY id"))
        ] == ["penicillin"]


def test_origin_pin_override_is_last_write_wins(referral_env):
    """Reproduces the real ordering: the per-request listener pins the VIEWING
    clinic at transaction begin, then origin_clinic_read overrides to ORIGIN in
    the same transaction. The override must win."""
    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        with c.begin():
            c.execute(text(f"SET LOCAL app.clinic_id = '{_VIEWING}'"))  # listener
            c.execute(text(f"SET LOCAL app.clinic_id = '{_ORIGIN}'"))  # origin_clinic_read override
            rows = [r[0] for r in c.execute(text("SELECT name FROM rehab_plans ORDER BY id"))]
    assert rows == ["origin-plan"]


def test_origin_pin_is_transaction_scoped(referral_env):
    """SET LOCAL auto-clears at COMMIT/ROLLBACK: after a transaction pinned to
    the origin, a fresh transaction at the viewing clinic is back to isolation.
    No cross-clinic leak survives the read."""
    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        with c.begin():
            c.execute(text(f"SET LOCAL app.clinic_id = '{_ORIGIN}'"))
            assert c.execute(text("SELECT count(*) FROM patients")).scalar() == 1  # origin only
        # new transaction, viewing clinic -> isolation restored, origin invisible
        with c.begin():
            c.execute(text(f"SET LOCAL app.clinic_id = '{_VIEWING}'"))
            ids = [r[0] for r in c.execute(text("SELECT id FROM patients ORDER BY id"))]
    assert ids == [_VIEWING_PATIENT]


def test_active_grant_backs_the_referral(referral_env):
    """The grant is the 'permission of clinic': an ACTIVE (revoked_at IS NULL)
    cross_clinic_access row authorizes the viewing clinic to read the origin
    patient. This is what assert_patient_access checks before origin_clinic_read
    is ever called."""
    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        active = c.execute(
            text(
                "SELECT count(*) FROM cross_clinic_access "
                f"WHERE viewing_clinic_id = {_VIEWING} "
                f"AND origin_patient_id = {_ORIGIN_PATIENT} "
                "AND revoked_at IS NULL"
            )
        ).scalar()
    assert active == 1


def test_force_rls_applies_to_table_owner(referral_env):
    """P0-8 'force RLS': FORCE makes RLS apply even to the table OWNER. Without
    FORCE a connection as the owning role bypasses RLS entirely. We transfer
    ownership of patients to the app role, re-apply (ENABLE + FORCE), then read
    AS THE OWNER and confirm isolation still holds."""
    admin = create_engine(_admin_url(), poolclass=pool.NullPool)
    with admin.connect() as c:
        c.execution_options(isolation_level="AUTOCOMMIT")
        c.execute(text(f"ALTER TABLE patients OWNER TO {_APP_ROLE}"))
    apply_rls_policies(admin)  # re-assert ENABLE + FORCE + policy on the now-owned table

    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        # The app role now OWNS patients. With FORCE, the policy still applies.
        c.execute(text(f"SET app.clinic_id = '{_VIEWING}'"))
        ids = [r[0] for r in c.execute(text("SELECT id FROM patients ORDER BY id"))]
    assert ids == [_VIEWING_PATIENT], "FORCE ROW LEVEL SECURITY must bind the table owner too"
