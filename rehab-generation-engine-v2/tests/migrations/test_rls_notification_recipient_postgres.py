"""Execute Stage-4 notification policies as a non-owner, non-BYPASSRLS role.

SQLite and owner/superuser assertions cannot prove PostgreSQL RLS. This module
creates an isolated schema with the production table names, applies the exact
generated DDL, and performs reads/writes through a dedicated least-privilege
role. No assertion relies on app-layer filters.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text

from app.db.rls import _recipient_scoped_policy_sql

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    "postgresql" not in TEST_URL,
    reason="recipient RLS enforcement requires TEST_DATABASE_URL=postgresql...",
)

_ROLE = "rls_notification_probe_role"
_PASSWORD = "rls_notification_probe_pw"
_SCHEMA = "rls_notification_probe"


def _role_url() -> str:
    tail = TEST_URL.split("://", 1)[1].split("@", 1)[1]
    return f"postgresql+psycopg2://{_ROLE}:{_PASSWORD}@{tail}"


@pytest.fixture(scope="module")
def pg_pair():
    admin = create_engine(TEST_URL, future=True, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            may_create = conn.execute(
                text("SELECT rolcreaterole OR rolsuper FROM pg_roles WHERE rolname=current_user")
            ).scalar()
    except Exception as exc:
        pytest.skip(f"cannot reach the test Postgres server: {exc}")
    if not may_create:
        pytest.skip("TEST_DATABASE_URL must be able to create a non-owner RLS probe role")

    with admin.connect() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{_SCHEMA}" CASCADE'))
        if conn.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname=:role"), {"role": _ROLE}
        ).first():
            conn.execute(text(f"DROP OWNED BY {_ROLE} CASCADE"))
        conn.execute(text(f"DROP ROLE IF EXISTS {_ROLE}"))
        conn.execute(
            text(f"CREATE ROLE {_ROLE} LOGIN PASSWORD '{_PASSWORD}' NOSUPERUSER NOBYPASSRLS")
        )
        conn.execute(text(f'CREATE SCHEMA "{_SCHEMA}"'))
        conn.execute(text(f'SET search_path TO "{_SCHEMA}"'))
        conn.execute(
            text(
                "CREATE TABLE patients (id int primary key, user_id int, clinic_id int not null, enrollment_status text not null)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE doctor_clinic_memberships (doctor_user_id int, clinic_id int, status text, left_at timestamptz)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE caregiver_links (id int primary key, patient_id int not null, caregiver_user_id int, is_active boolean not null)"
            )
        )
        conn.execute(
            text("CREATE TABLE nurse_visits (patient_id int not null, assigned_nurse_user_id int)")
        )
        conn.execute(
            text(
                "CREATE TABLE notifications (id int primary key, user_id int not null, patient_id int)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE caregiver_alerts (id int primary key, caregiver_link_id int not null, "
                "patient_id int not null, alert_type text not null)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO patients VALUES (1,10,1,'active'),(2,60,2,'active'),(3,70,1,'discharged')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO doctor_clinic_memberships VALUES (20,1,'active',NULL),(21,1,'left',now())"
            )
        )
        conn.execute(
            text("INSERT INTO caregiver_links VALUES (1,1,30,true),(2,1,31,false),(3,2,32,true)")
        )
        conn.execute(text("INSERT INTO nurse_visits VALUES (1,40)"))
        conn.execute(
            text(
                "INSERT INTO notifications VALUES (1,10,1),(2,10,2),(3,20,NULL),(4,30,NULL),(5,40,NULL),(6,50,NULL),(7,60,2),(8,21,NULL),(9,70,NULL)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO caregiver_alerts VALUES "
                "(1,1,1,'high_pain'),(2,2,1,'high_pain'),(3,3,2,'high_pain'),"
                "(4,1,2,'high_pain'),(5,2,1,'access_revoked')"
            )
        )
        for table in (
            "patients",
            "doctor_clinic_memberships",
            "caregiver_links",
            "nurse_visits",
            "notifications",
            "caregiver_alerts",
        ):
            conn.execute(text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO {_ROLE}'))
        conn.execute(text(f'GRANT USAGE ON SCHEMA "{_SCHEMA}" TO {_ROLE}'))
        for table in ("notifications", "caregiver_alerts"):
            for statement in _recipient_scoped_policy_sql(table, strict=True):
                conn.execute(text(statement))

    app = create_engine(_role_url(), future=True)
    with app.connect() as conn:
        assert (
            conn.execute(text("SELECT usesuper FROM pg_user WHERE usename=current_user")).scalar()
            is False
        )
        assert (
            conn.execute(
                text("SELECT rolbypassrls FROM pg_roles WHERE rolname=current_user")
            ).scalar()
            is False
        )
    yield admin, app
    app.dispose()
    with admin.connect() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{_SCHEMA}" CASCADE'))
        conn.execute(text(f"DROP OWNED BY {_ROLE} CASCADE"))
        conn.execute(text(f"DROP ROLE IF EXISTS {_ROLE}"))
    admin.dispose()


def _ids(app, table: str, clinic: int | None = None, user: int | None = None) -> list[int]:
    with app.begin() as conn:
        conn.execute(text(f'SET LOCAL search_path TO "{_SCHEMA}"'))
        if clinic is not None:
            conn.execute(text(f"SET LOCAL app.clinic_id = {int(clinic)}"))
        if user is not None:
            conn.execute(text(f"SET LOCAL app.user_id = {int(user)}"))
        return list(conn.execute(text(f"SELECT id FROM {table} ORDER BY id")).scalars())


def test_missing_context_fails_closed_for_both_surfaces(pg_pair):
    _, app = pg_pair
    assert _ids(app, "notifications") == []
    assert _ids(app, "caregiver_alerts") == []


def test_notification_requires_recipient_affiliation_and_patient_clinic(pg_pair):
    _, app = pg_pair
    # patient recipient, active doctor, active caregiver and assigned nurse.
    # Cross-clinic patient, outsider, departed doctor and discharged patient are hidden.
    assert _ids(app, "notifications", clinic=1, user=10) == [1]
    assert _ids(app, "notifications", clinic=1, user=20) == [3]
    assert _ids(app, "notifications", clinic=1, user=30) == [4]
    assert _ids(app, "notifications", clinic=1, user=40) == [5]
    assert _ids(app, "notifications", clinic=1, user=50) == []
    assert _ids(app, "notifications", clinic=2, user=60) == [7]


def test_caregiver_alert_requires_exact_active_link_and_patient_clinic(pg_pair):
    _, app = pg_pair
    assert _ids(app, "caregiver_alerts", clinic=1, user=30) == [1]
    # 31's link is revoked: alert 2 is clinical and stays hidden, while alert 5
    # is the notice telling them so (see the access-notice test below).
    assert _ids(app, "caregiver_alerts", clinic=1, user=31) == [5]
    assert _ids(app, "caregiver_alerts", clinic=2, user=32) == [3]


def test_cross_clinic_notification_write_is_rejected(pg_pair):
    _, app = pg_pair
    from psycopg2 import errors as pg_errors

    with pytest.raises(Exception) as exc:
        with app.begin() as conn:
            conn.execute(text(f'SET LOCAL search_path TO "{_SCHEMA}"'))
            conn.execute(text("SET LOCAL app.clinic_id = 1"))
            conn.execute(text("SET LOCAL app.user_id = 60"))
            conn.execute(text("INSERT INTO notifications VALUES (100,60,2)"))
    assert isinstance(exc.value.orig, pg_errors.InsufficientPrivilege)


def test_mismatched_caregiver_link_write_is_rejected(pg_pair):
    _, app = pg_pair
    from psycopg2 import errors as pg_errors

    with pytest.raises(Exception) as exc:
        with app.begin() as conn:
            conn.execute(text(f'SET LOCAL search_path TO "{_SCHEMA}"'))
            conn.execute(text("SET LOCAL app.clinic_id = 1"))
            conn.execute(text("SET LOCAL app.user_id = 30"))
            conn.execute(text("INSERT INTO caregiver_alerts VALUES (100,1,2,'high_pain')"))
    assert isinstance(exc.value.orig, pg_errors.InsufficientPrivilege)


def test_access_notice_outlives_the_link_it_revokes(pg_pair):
    """A revocation notice is written against the link it deactivates.

    Requiring `is_active` made that notice unwritable and unreadable, so
    "Kamola is told when you do" was false in exactly the case it promised.
    `caregiver_alert_filter` carves out the same two types; this proves the
    database backstop agrees with it, and that the carve-out is narrow —
    a clinical alert on a revoked link stays hidden either way.
    """
    from psycopg2 import errors as pg_errors

    _, app = pg_pair

    # Readable: the notice (5), never the clinical row (2), on revoked link 2.
    assert _ids(app, "caregiver_alerts", clinic=1, user=31) == [5]

    # Writable: the revoke path inserts against the link it just deactivated.
    with app.connect() as conn:
        conn.execute(text(f'SET LOCAL search_path TO "{_SCHEMA}"'))
        conn.execute(text("SET LOCAL app.clinic_id = 1"))
        conn.execute(text("SET LOCAL app.user_id = 31"))
        conn.execute(text("INSERT INTO caregiver_alerts VALUES (101,2,1,'access_revoked')"))
        conn.rollback()  # leave no residue for later assertions

    # Still closed: a clinical alert on that same revoked link is refused.
    with pytest.raises(Exception) as exc:
        with app.begin() as conn:
            conn.execute(text(f'SET LOCAL search_path TO "{_SCHEMA}"'))
            conn.execute(text("SET LOCAL app.clinic_id = 1"))
            conn.execute(text("SET LOCAL app.user_id = 31"))
            conn.execute(text("INSERT INTO caregiver_alerts VALUES (102,2,1,'high_pain')"))
    assert isinstance(exc.value.orig, pg_errors.InsufficientPrivilege)

    # Still closed across clinics: an access notice cannot cross a tenant.
    with pytest.raises(Exception) as exc:
        with app.begin() as conn:
            conn.execute(text(f'SET LOCAL search_path TO "{_SCHEMA}"'))
            conn.execute(text("SET LOCAL app.clinic_id = 2"))
            conn.execute(text("SET LOCAL app.user_id = 31"))
            conn.execute(text("INSERT INTO caregiver_alerts VALUES (103,2,1,'access_revoked')"))
    assert isinstance(exc.value.orig, pg_errors.InsufficientPrivilege)
