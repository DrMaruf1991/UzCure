"""Real PostgreSQL regression for the deployed patient enrollment/authority failure."""

import os
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import Response
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_current_user
from app.api.endpoints import auth, patients
from app.core.exception_handler import AppException
from app.core.security import create_access_token
from app.db import rls_session
from app.db.database import SessionLocal
from app.db.rls import _policy_sql
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.user import User
from app.models.user_session import UserSession
from app.schemas.patient import CreatePatientRequest
from app.schemas.responses import AuthMeUpdateRequest

pytestmark = pytest.mark.skipif(
    "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
    reason="Requires isolated PostgreSQL",
)


@pytest.fixture
def enrollment_db(monkeypatch):
    no_sms = Mock(side_effect=AssertionError("Existing-account enrollment must not send SMS"))
    monkeypatch.setattr(patients, "enqueue_sms", no_sms)
    with SessionLocal() as db:
        db.add_all(
            [
                Clinic(id=1, slug="pilot-one", name="Pilot One", is_active=True),
                Clinic(id=2, slug="pilot-two", name="Pilot Two", is_active=True),
            ]
        )
        db.add_all(
            [
                User(id=1, role="doctor", is_active=True, hashed_password="test-doctor"),
                User(id=2, role="doctor", is_active=True, hashed_password="test-doctor"),
                User(
                    id=4,
                    role="patient",
                    is_active=True,
                    hashed_password="existing-test-password",
                    full_name="Synthetic Enrollment Regression",
                    phone="+998900001004",
                ),
            ]
        )
        db.commit()
        db.add_all([Doctor(user_id=1, is_verified=True), Doctor(user_id=2, is_verified=True)])
        db.add_all(
            [
                DoctorClinicMembership(doctor_user_id=1, clinic_id=1, status="active"),
                DoctorClinicMembership(doctor_user_id=2, clinic_id=2, status="active"),
            ]
        )
        db.add_all(
            [
                UserSession(
                    id=7,
                    user_id=4,
                    is_active=True,
                    expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                ),
                UserSession(
                    id=8,
                    user_id=1,
                    is_active=True,
                    expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                ),
            ]
        )
        db.commit()
        yield db
        no_sms.assert_not_called()


def test_repair_existing_patient_creates_only_scoped_enrollment_and_assignment(enrollment_db):
    db = enrollment_db
    payload = CreatePatientRequest(
        full_name="Synthetic Enrollment Regression", phone="+998900001004"
    )
    def register(clinic_id, doctor_id):
        return patients.create_patient(
            payload=payload,
            current_user=SimpleNamespace(id=doctor_id, role="doctor"),
            db=db,
            clinic_id=clinic_id,
        )

    results = []
    for clinic_id, doctor_id in [(1, 1), (2, 2)]:
        results.append(register(clinic_id, doctor_id))
        # S5: registering an account already active in this clinic is refused, not merged.
        with pytest.raises(AppException) as refused:
            register(clinic_id, doctor_id)
        assert refused.value.code == "PATIENT_ALREADY_REGISTERED"
    assert [r["created_new_enrollment"] for r in results] == [True, True]
    assert all(r["created_new_user"] is False and r["sms_dispatched"] is False for r in results)
    assert all(r["user_id"] == 4 for r in results)
    assert results[0]["patient_id"] != results[1]["patient_id"]
    assert db.query(User).count() == 3
    assert db.query(Patient).count() == 2
    assert db.query(DoctorPatient).count() == 2
    assert db.get(User, 4).hashed_password == "existing-test-password"


@pytest.mark.asyncio
@pytest.mark.parametrize("role,user_id,sid", [("patient", 4, 7), ("doctor", 1, 8)])
@pytest.mark.parametrize("read_only", [False, True])
async def test_current_grants_control_existing_workspace_tokens_in_each_clinic(
    enrollment_db,
    role,
    user_id,
    sid,
    read_only,
):
    db = enrollment_db
    patient = Patient(user_id=4, clinic_id=1, enrollment_status="active")
    db.add(patient)
    db.commit()
    grant = (
        patient
        if role == "patient"
        else db.query(DoctorClinicMembership)
        .filter_by(
            doctor_user_id=1,
            clinic_id=1,
        )
        .one()
    )
    host_clinic = db.get(Clinic, 1)
    for clinic_id, available in [(1, True), (2, False), (1, False), (1, True)]:
        if role == "patient":
            grant.enrollment_status = "active" if available else "discharged"
            grant.discharged_at = None if available else datetime.now(timezone.utc)
        else:
            grant.status = "active" if available else "inactive"
        db.commit()
        token = create_access_token(
            subject=str(user_id),
            role=role,
            sid=str(sid),
            current_clinic_id=clinic_id,
            workspace_session=True,
            workspace_read_only=read_only,
        )
        request = SimpleNamespace(url=SimpleNamespace(path="/api/session-context"))
        user = await get_current_user(request=request, token=token, db=db, clinic=host_clinic)
        result = auth.session_context(
            request=SimpleNamespace(cookies={}),
            response=Response(),
            token=token,
            current_user=user,
            clinic=host_clinic,
        )
        assert user.current_clinic.id == clinic_id
        assert result["workspace_context_available"] is available
        assert result["current_clinic_id"] == (clinic_id if available else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("update", [False, True])
async def test_profile_uses_the_same_signed_clinic_as_session_context(enrollment_db, update):
    db = enrollment_db
    token = create_access_token(
        subject="1", role="doctor", sid="8", current_clinic_id=1, workspace_session=True
    )
    host_clinic = db.get(Clinic, 2)
    request = SimpleNamespace(url=SimpleNamespace(path="/api/auth/me"))
    user = await get_current_user(request=request, token=token, db=db, clinic=host_clinic)
    if update:
        result = auth.update_me(
            payload=AuthMeUpdateRequest(), current_user=user, clinic=host_clinic, db=db
        )
    else:
        result = auth.me(current_user=user, clinic=host_clinic, db=db)
        assert result["membership_status"] == "active"
    assert result["current_clinic_id"] == 1
    assert result["current_clinic_slug"] == "pilot-one"


_RLS_PROBE_ROLE = "p2t1_throttle_rls_probe_role"
# Generated once per test run, never written to source or logged: this role
# only ever exists for the duration of one test (created and dropped in
# strict_rls_patients_probe below), so there is nothing to remember it for.
_RLS_PROBE_PW = secrets.token_hex(16)


def _probe_role_url(test_url: str) -> str:
    """TEST_DATABASE_URL rewritten to connect as the probe role."""
    tail = test_url.split("://", 1)[1].split("@", 1)[1]
    return f"postgresql+psycopg2://{_RLS_PROBE_ROLE}:{_RLS_PROBE_PW}@{tail}"


@pytest.fixture
def strict_rls_patients_probe(monkeypatch):
    """A dedicated NON-SUPERUSER, NOBYPASSRLS role that row-level security
    actually applies to, with the fail-closed `patients` policy forced on.

    Mirrors tests/migrations/test_rls_strict_fail_closed.py:54-108. The
    project's own local recipe (scripts/pg_test_db.sh) sets TEST_DATABASE_URL
    to connect as the stock `postgres` superuser, and a superuser bypasses
    row-level security even under FORCE ROW LEVEL SECURITY -- so a test that
    read through SessionLocal (bound to that same superuser role for the whole
    harness) would pass or fail independent of whether
    apply_rls_context_to_transaction is correct. Both the authenticated flow
    and the follow-up read have to run as this role for the assertion to mean
    anything.

    Teardown restores only what this fixture changed: the probe role and its
    grants are dropped, and the strict policy on `patients` is put back to the
    permissive one the session-scoped harness fixture (_pg_build_schema in
    tests/conftest.py) applies for every other test. `patients` already has
    ENABLE + FORCE ROW LEVEL SECURITY from that same session fixture before
    this one ever runs, so there is nothing to disable here -- this fixture
    only ever swaps the policy body, never the table's RLS enablement.
    """
    monkeypatch.setenv("FEATURE_FLAG_RLS_STRICT", "1")
    test_url = os.environ.get("TEST_DATABASE_URL", "")
    admin = create_engine(test_url, future=True, isolation_level="AUTOCOMMIT")

    with admin.connect() as c:
        if c.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": _RLS_PROBE_ROLE}
        ).first():
            c.execute(text(f"DROP OWNED BY {_RLS_PROBE_ROLE} CASCADE"))
        c.execute(text(f"DROP ROLE IF EXISTS {_RLS_PROBE_ROLE}"))
        c.execute(
            text(
                f"CREATE ROLE {_RLS_PROBE_ROLE} LOGIN PASSWORD '{_RLS_PROBE_PW}' "
                "NOSUPERUSER NOBYPASSRLS"
            )
        )
        c.execute(text(f"GRANT USAGE ON SCHEMA public TO {_RLS_PROBE_ROLE}"))
        # Only the grants the authenticated flow's own reads/writes need: the
        # auth-chain tables (unprotected by RLS) plus SELECT on the one
        # RLS-protected table this test reads through the probe role.
        # patient_enrollment_events too: `Patient.enrollment_events` is
        # lazy="selectin", so reading patients through the ORM reads it.
        for table in (
            "clinics",
            "users",
            "doctor_clinic_memberships",
            "patients",
            "patient_enrollment_events",
            # get_current_user reads the doctor row on every authenticated request
            # since the specialty hold (_hold_a_doctor_without_a_specialty) landed,
            # so the auth chain this probe role has to walk now includes `doctors`.
            "doctors",
        ):
            c.execute(text(f"GRANT SELECT ON {table} TO {_RLS_PROBE_ROLE}"))
        # UPDATE too: _authenticate_session stamps user_sessions.last_seen_at
        # on the first (non-throttled) request.
        c.execute(text(f"GRANT SELECT, UPDATE ON user_sessions TO {_RLS_PROBE_ROLE}"))

    with admin.begin() as c:
        for stmt in _policy_sql("patients", strict=True):
            c.execute(text(stmt))

    probe_engine = create_engine(_probe_role_url(test_url), future=True)
    with probe_engine.connect() as c:
        is_super = c.execute(
            text("SELECT usesuper FROM pg_user WHERE usename = current_user")
        ).scalar()
        bypasses_rls = c.execute(
            text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).scalar()
    # Fail loudly rather than silently measuring a connection RLS does not
    # apply to. A skip here would look like coverage; it is not.
    assert is_super is False, "probe role must not be a superuser or RLS proves nothing"
    assert bypasses_rls is False, "probe role must not bypass RLS or RLS proves nothing"

    yield probe_engine

    probe_engine.dispose()
    with admin.begin() as c:
        for stmt in _policy_sql("patients", strict=False):
            c.execute(text(stmt))
    with admin.connect() as c:
        c.execute(text(f"DROP OWNED BY {_RLS_PROBE_ROLE} CASCADE"))
        c.execute(text(f"DROP ROLE IF EXISTS {_RLS_PROBE_ROLE}"))
    admin.dispose()


@pytest.mark.asyncio
async def test_a_throttled_second_request_still_scopes_its_read_to_its_own_clinic(
    strict_rls_patients_probe,
):
    """P2-T1 fix round 1 (review Important-2 / Cannot-verify item), fixed again
    in round 2: the throttle means most requests no longer commit inside
    `_authenticate_session`, so the route runs inside the SAME transaction
    `resolve_clinic` opened before the identity was known. `_clinic_access`
    re-applies the identity to that already-open transaction via
    `apply_rls_context_to_transaction`; this is the only test that exercises
    that bridge against real Postgres row-level security rather than the fake
    session the unit tests use (`AuthorityDB` has no `get_bind` and
    short-circuits there, per rls_session.py:140-141).

    Round 1 ran this through `SessionLocal`, which the project's documented
    local recipe (scripts/pg_test_db.sh) binds to the `postgres` superuser --
    and a superuser bypasses row-level security unconditionally, so that
    version would have shown both clinics' rows regardless of whether the code
    under test was correct. Both the authenticated flow AND the follow-up read
    now run through the `strict_rls_patients_probe` fixture's dedicated
    non-superuser role, so the policy actually applies to what this test reads.
    """
    probe_engine = strict_rls_patients_probe

    with SessionLocal() as admin_db:
        admin_db.add_all(
            [
                Clinic(id=101, slug="strict-rls-one", name="Strict RLS One", is_active=True),
                Clinic(id=102, slug="strict-rls-two", name="Strict RLS Two", is_active=True),
                User(id=101, role="doctor", is_active=True, hashed_password="test-doctor"),
            ]
        )
        # The membership and session below reference these rows by column
        # only, with no relationship() to order the flush: written first,
        # or the membership's users FK can be checked before user 101 exists.
        admin_db.flush()
        admin_db.add_all(
            [
                Patient(clinic_id=101, enrollment_status="active"),
                Patient(clinic_id=102, enrollment_status="active"),
            ]
        )
        admin_db.add(DoctorClinicMembership(doctor_user_id=101, clinic_id=101, status="active"))
        admin_db.add(
            UserSession(
                id=101,
                user_id=101,
                is_active=True,
                expires_at=datetime.now(timezone.utc) + timedelta(days=1),
            )
        )
        admin_db.commit()

    # Negative control: a fresh connection with NO clinic context applied must
    # see NOTHING under the strict policy, patients rows from this test (and
    # from every other test in this session) included. Without this, "sees
    # only clinic 101" could just as well mean "the probe role secretly sees
    # everything and clinic 102 happens not to match a stray filter" -- i.e.
    # the test could pass vacuously even if RLS were not actually engaged.
    with probe_engine.begin() as conn:
        unscoped_count = conn.execute(text("SELECT count(*) FROM patients")).scalar()
    assert unscoped_count == 0, (
        "negative control failed: the probe role saw rows with no clinic "
        f"context under the strict policy (count={unscoped_count}); RLS is "
        "not actually being enforced for this role, so the real assertion "
        "below would prove nothing"
    )

    clinic = SimpleNamespace(id=101)
    token = create_access_token(subject="101", role="doctor", sid="101", current_clinic_id=101)
    request = SimpleNamespace(url=SimpleNamespace(path="/api/plans/jobs/job-1"))

    ProbeSession = sessionmaker(bind=probe_engine, future=True)
    db = ProbeSession()
    web_scope_token = rls_session.set_web_scope(True)
    try:
        # Request 1: mirror resolve_clinic's own pre-identity query, which
        # opens a transaction before authentication knows the clinic. This
        # session was never stamped -> _authenticate_session commits, which
        # ends the transaction cleanly (like the request boundary would).
        rls_session.set_current_clinic(None)
        db.query(Clinic).filter(Clinic.id == 101).first()
        await get_current_user(request=request, token=token, db=db, clinic=clinic)
        db.commit()

        # Request 2, inside the 60s throttle window: same pre-identity
        # transaction shape, but this time _authenticate_session does NOT
        # commit, so nothing re-triggers SQLAlchemy's after_begin listener --
        # only the explicit apply_rls_context_to_transaction bridge can fix
        # this transaction's clinic identity.
        rls_session.set_current_clinic(None)
        db.query(Clinic).filter(Clinic.id == 101).first()
        await get_current_user(request=request, token=token, db=db, clinic=clinic)

        visible_clinics = {p.clinic_id for p in db.query(Patient).all()}
    finally:
        db.close()
        rls_session.reset_web_scope(web_scope_token)
        rls_session.set_current_clinic(None)
        rls_session.set_current_user(None)

    assert visible_clinics == {101}, (
        "the throttled request's transaction must stay scoped to its own "
        f"clinic under RLS, saw: {visible_clinics}"
    )
