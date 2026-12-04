"""Right-to-erasure must leave nothing behind that names the patient.

`POST /api/gdpr/delete` does two different things. It ANONYMIZES the patient
row — `users.full_name` becomes `DELETED_<id>`, `patients.diagnosis` becomes
`"DELETED"` — and it DELETES from a hand-maintained list of 50 tables. The
patient row itself survives, which is deliberate: the clinic keeps an aggregate
audit trail.

That design has a consequence nobody wrote down. Every child table declares
`ForeignKey("patients.id", ondelete="CASCADE")`, so it is easy to assume the
database sweeps them. It does not: a cascade fires on DELETE, and the patient
row is never deleted. A table is erased if, and only if, someone added it to
the list by hand.

`test_gdpr_erasure_schema_drift` already proves every table ON the list is real.
These tests ask the other question — what is not on it — and they ask it by
seeding rows and calling the endpoint, because the list is 50 literal SQL
statements and reading them is exactly how this was missed.

Requires Postgres.
"""
from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="the erasure cascade is raw PostgreSQL",
    ),
]

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "ErasureGate123!"
PHONE = "+998945100001"
SLUG = "erasure_gate"


@pytest.fixture
def erased_patient():
    """One patient carrying PHI in four tables, erased. Yields their id."""
    from app.models.clinic import Clinic
    from app.models.patient import Patient
    from app.models.patient_identity import PatientAlias, PatientIdentifier
    from app.models.patient_lab_result import PatientLabResult
    from app.models.patient_vital_sign import PatientVitalSign
    from app.models.user import User

    db = SessionLocal()
    try:
        clinic = Clinic(slug=SLUG, name="Erasure Gate")
        db.add(clinic)
        db.flush()

        user = User(role="patient", is_active=True, hashed_password=get_password_hash(PWD))
        user.phone = PHONE
        user.full_name = "Erasure Subject"
        db.add(user)
        db.flush()

        patient = Patient(
            clinic_id=clinic.id, user_id=user.id, enrollment_status="active", diagnosis="stroke"
        )
        db.add(patient)
        db.flush()
        pid = patient.id

        # A national identifier and a former name: the two things that make a
        # "deleted" record trivially re-identifiable if they survive.
        db.add(PatientIdentifier(patient_id=pid, system="national_id", value_hash="a" * 64))
        db.add(PatientAlias(patient_id=pid, name_hash="b" * 64, source="correction"))
        # Two clinical measurements: PHI by any definition.
        db.add(PatientVitalSign(patient_id=pid, systolic_bp=158, diastolic_bp=94, heart_rate=72))
        db.add(
            PatientLabResult(
                patient_id=pid, test_name="HbA1c", test_category="chemistry", value=7.8, unit="%"
            )
        )
        db.commit()
    finally:
        db.close()

    client = TestClient(app)
    login = client.post(
        "/api/auth/login", json={"phone": PHONE, "password": PWD}, headers={"X-Clinic-Slug": SLUG}
    )
    assert login.status_code == 200, f"login: {login.text[:200]}"
    client.cookies.clear()
    erase = client.post(
        "/api/gdpr/delete",
        headers={
            "Authorization": f"Bearer {_session_access_token(login)}",
            "X-Clinic-Slug": SLUG,
        },
        json={},
    )
    assert erase.status_code == 200, f"erasure: {erase.status_code} {erase.text[:200]}"
    yield pid


def _rows(pid, table):
    db = SessionLocal()
    try:
        return db.execute(
            text(f"SELECT count(*) FROM {table} WHERE patient_id = :pid"), {"pid": pid}
        ).scalar()
    finally:
        db.close()


def test_the_endpoint_reports_success(erased_patient):
    """Pinned first, because it is the reason the gap is invisible.

    The caller is told the erasure succeeded. Every assertion below is about
    data that is still there after that success.
    """
    from app.models.patient import Patient

    db = SessionLocal()
    try:
        # Read through the ORM: `patients.diagnosis` is EncryptedString, so raw
        # SQL hands back ciphertext and would pass this assertion for no reason.
        patient = db.query(Patient).filter(Patient.id == erased_patient).one()
        assert patient.diagnosis == "DELETED", "the anonymization half does work"
        assert patient.user.full_name == f"DELETED_{erased_patient}"
        assert patient.user.phone is None
    finally:
        db.close()


class TestWhatTheCascadeDoesNotReach:
    """DEFECT. Each test states what erasure is supposed to mean and fails today.

    FIXED 2026-09-18, and these four are now plain assertions. They did exactly what
    they were written to do: the strict markers XPASSed on the fix, turned the suite
    red, and forced the re-grade rather than letting it land unnoticed.

    These four were the evidenced ones. The rule behind them now has its own guard --
    tests/api/test_erasure_reaches_every_patient_table.py derives from the mapped
    metadata that every table carrying a patient_id is either erased, retained with a
    stated reason, or named as an open retention decision. 33 tables are still in that
    last category; a new one cannot quietly join them.
    """

    def test_the_national_identifier_is_gone(self, erased_patient):
        assert _rows(erased_patient, "patient_identifiers") == 0

    def test_former_names_are_gone(self, erased_patient):
        assert _rows(erased_patient, "patient_aliases") == 0

    def test_recorded_vital_signs_are_gone(self, erased_patient):
        assert _rows(erased_patient, "patient_vital_signs") == 0

    def test_laboratory_results_are_gone(self, erased_patient):
        assert _rows(erased_patient, "patient_lab_results") == 0


def test_the_cascade_is_a_hand_maintained_list_and_that_is_the_root(erased_patient):
    """The mechanism, so the fix is obvious and the count is not folklore.

    Not a style objection: the ON DELETE CASCADE on every one of these tables
    is real and correct, and it simply never fires, because erasure retains the
    patient row. Anyone reading the models would conclude the opposite — which
    is the trap this test exists to mark.
    """
    db = SessionLocal()
    try:
        cascading = db.execute(
            text(
                """
                SELECT count(*) FROM information_schema.referential_constraints rc
                JOIN information_schema.constraint_column_usage ccu
                  ON rc.unique_constraint_name = ccu.constraint_name
                WHERE ccu.table_name = 'patients' AND rc.delete_rule = 'CASCADE'
                """
            )
        ).scalar()
        survivor = db.execute(
            text("SELECT count(*) FROM patients WHERE id = :pid"), {"pid": erased_patient}
        ).scalar()
    finally:
        db.close()

    assert cascading > 0, "tables do declare ON DELETE CASCADE against patients"
    assert survivor == 1, (
        "the patient row survives erasure by design, so not one of those "
        f"{cascading} cascades fires — every table is erased by hand or not at all"
    )
