"""End-to-end regression test for the canonical test-account seeder.

Proves the seven role accounts the product owner relies on are recreated by
``app.seeds.seed_test_users.seed`` with a working login + the exact relational
graph each role needs (mirrors ``app/api/deps/patient_access.py``), and that the
seeder is idempotent (running it twice creates no duplicates).

Postgres-only: the seeder touches several tables whose siblings use JSONB/ARRAY,
and the conftest Postgres harness builds the full ORM schema. Skipped on SQLite.
"""

import pytest
from fastapi import HTTPException

from app.db.database import SessionLocal
from app.db.database import engine as _db_engine

pytestmark = pytest.mark.skipif(
    _db_engine.dialect.name != "postgresql",
    reason="Seeder builds a relational graph across Postgres-harness tables.",
)

from app.api.deps.patient_access import assert_patient_access
from app.core.encryption import hash_field
from app.core.security import verify_password
from app.models.caregiver import CaregiverLink
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.nurse_visit import NurseVisit
from app.models.patient import Patient
from app.models.territory import CareOrganizationMember, TerritorialAssignment
from app.models.user import User
from app.seeds.seed_test_users import SEED_PASSWORD_ENV, TEST_USERS, seed

# A password used ONLY by this test. The seeder no longer carries credentials in
# source (see tests/unit/test_seed_password_from_env.py); it reads
# SEED_TEST_USER_PASSWORD at run time and refuses to seed without it. This value
# is deliberately not any real account password — it exists to prove the seeded
# rows are loginable with whatever the operator supplied.
_TEST_PASSWORD = "pytest-only-Seed-Pw-42"


def _patient_row(db):
    pu = db.query(User).filter(User.phone_hash == hash_field("+998901234502")).first()
    return db.query(Patient).filter(Patient.user_id == pu.id).first()


def test_seed_creates_seven_working_accounts_with_access(monkeypatch):
    monkeypatch.setenv("SEED_TEST_USERS", "true")
    monkeypatch.setenv(SEED_PASSWORD_ENV, _TEST_PASSWORD)
    # 61238d9f carved `admin` out of the shared password (a shared QA password
    # must not create a super-admin); this end-to-end test still exercises all
    # seven roles, so it supplies admin's own explicit variable too.
    monkeypatch.setenv(f"{SEED_PASSWORD_ENV}_ADMIN", _TEST_PASSWORD)
    seed()

    db = SessionLocal()
    try:
        patient = _patient_row(db)
        assert patient is not None

        for _label, phone, role in TEST_USERS:
            user = db.query(User).filter(User.phone_hash == hash_field(phone)).first()
            assert user is not None, f"user {phone} not seeded"
            assert user.role == role
            assert user.is_active and user.phone_verified
            # The login path: phone_hash lookup + bcrypt verify.
            assert verify_password(_TEST_PASSWORD, user.hashed_password), f"login broken for {role}"
            # Each clinical role can reach the test patient via the canonical
            # guard (patient reaches their own row). The admin is refused by it:
            # system administration is not clinical access (2026-09-29,
            # app/api/deps/patient_access.py); the seeded admin works through
            # /api/admin/* instead. This test pinned "admin is unrestricted" before.
            if role == "admin":
                with pytest.raises(HTTPException) as refused:
                    assert_patient_access(db, user, patient.id, patient.clinic_id)
                assert refused.value.status_code == 403
            else:
                assert_patient_access(db, user, patient.id, patient.clinic_id)

        gp = db.query(User).filter(User.phone_hash == hash_field("+998901234505")).first()
        assignment = (
            db.query(TerritorialAssignment)
            .filter(
                TerritorialAssignment.patient_id == patient.id,
                TerritorialAssignment.status == "active",
            )
            .first()
        )
        assert gp is not None and assignment is not None
        assert assignment.gp_user_id == gp.id
        assert (
            db.query(CareOrganizationMember)
            .filter(
                CareOrganizationMember.organization_id == assignment.organization_id,
                CareOrganizationMember.user_id == gp.id,
                CareOrganizationMember.member_role == "gp",
                CareOrganizationMember.is_active.is_(True),
            )
            .count()
            == 1
        )
    finally:
        db.close()


def test_seed_is_idempotent(monkeypatch):
    monkeypatch.setenv("SEED_TEST_USERS", "true")
    monkeypatch.setenv(SEED_PASSWORD_ENV, _TEST_PASSWORD)
    seed()
    seed()  # second run must not duplicate any row

    db = SessionLocal()
    try:
        patient = _patient_row(db)
        assert db.query(User).filter(User.role == "doctor").count() == 1
        assert db.query(Doctor).count() == 1
        assert db.query(DoctorClinicMembership).count() == 2  # doctor + clinic_admin
        assert db.query(DoctorPatient).filter(DoctorPatient.patient_id == patient.id).count() == 1
        assert db.query(CaregiverLink).filter(CaregiverLink.patient_id == patient.id).count() == 1
        assert db.query(NurseVisit).filter(NurseVisit.patient_id == patient.id).count() == 1
        assert (
            db.query(TerritorialAssignment)
            .filter(TerritorialAssignment.patient_id == patient.id)
            .count()
            == 1
        )
    finally:
        db.close()


def test_seed_respects_disable_flag(monkeypatch):
    monkeypatch.setenv("SEED_TEST_USERS", "false")
    # Must no-op without raising even on an empty/disabled run.
    seed()
