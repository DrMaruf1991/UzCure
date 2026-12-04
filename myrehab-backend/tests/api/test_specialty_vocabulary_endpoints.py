"""Every specialty key works through the endpoints a doctor and an admin use.

ADD-SPEC-005/006/008: the doctor picks from GET /api/eb-feed/specialties at
sign-in and saves with PUT /api/eb-feed/profession; a clinic administrator
assigns with PUT /clinic-admin/doctors/{id}/specialty. A key that is listed but
rejected on save, or saved but not returned by GET /profession, breaks the
selection step. Real in-memory SQLite and the endpoint functions themselves.
"""

import pytest

from app.api.endpoints import admin, clinic_admin, eb_feed
from app.models.doctor import Doctor
from app.models.eb_notification import DoctorEBPreferences
from app.schemas.clinic_admin import DoctorSpecialtyAssignRequest
from app.services.specialty_domains import SPECIALTY_DOMAINS, SPECIALTY_LABELS
from tests.api import test_clinic_doctor_governance as governance
from tests.api.test_clinic_doctor_governance import (
    _add,
    _clinic,
    _clinic_admin,
    _doctor,
    _system_admin,
)
from tests.services.test_specialty_vocabulary import NEW_KEYS
from tests.fixture_schema import create_tables, drop_tables

LOCALES = {"en", "ru", "uz", "uz-Cyrl"}


@pytest.fixture
def db():
    """The governance module's in-memory SQLite schema, created per test."""
    import json
    import sqlite3

    tables = [*governance.TABLES, governance.EB_PREFERENCES_SQLITE]
    sqlite3.register_adapter(list, json.dumps)
    create_tables(governance.engine, tables)
    session = governance.TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        drop_tables(governance.engine, tables)
        sqlite3.adapters.pop((list, sqlite3.PrepareProtocol), None)


@pytest.fixture(autouse=True)
def _no_sms(monkeypatch):
    monkeypatch.setattr(clinic_admin, "enqueue_sms", lambda *a, **kw: None)


class TestTheCatalogue:
    def test_every_key_with_four_labels_in_a_stable_order(self):
        body = eb_feed.list_supported_specialties()
        assert set(body) == {"specialties", "labels"}
        assert body["specialties"] == sorted(SPECIALTY_DOMAINS)
        assert NEW_KEYS <= set(body["specialties"])
        # Labels also cover retired keys a stored profile may still hold (listed, never
        # selectable), so a screen never shows a raw key: intensive_care_medicine -> the
        # anesthesiologist-intensivist title. Was `set(labels) == set(specialties)`.
        from app.services.specialty_domains import RETIRED_SPECIALTY_KEYS

        assert set(body["labels"]) == set(body["specialties"]) | set(RETIRED_SPECIALTY_KEYS)
        for key, labels in body["labels"].items():
            assert set(labels) == LOCALES, key
            assert all(labels[locale] for locale in LOCALES), key
        assert body["labels"]["neurosurgery"] == SPECIALTY_LABELS["neurosurgery"]

    def test_every_reader_gets_the_same_titles_signed_in_or_not(self):
        # Was test_a_patient_cannot_read_it (403). ADD-SPEC-001/008: one label source for every
        # screen that shows a doctor's specialty, including the patient's care team, the
        # caregiver's views and public doctor profiles. The vocabulary carries no PHI.
        from fastapi.testclient import TestClient

        from app.main import app

        client = TestClient(app)
        response = client.get("/api/eb-feed/specialties")
        assert response.status_code == 200, response.text[:200]
        assert response.json()["labels"]["neurology"]["en"] == "Neurologist"
        assert "public" in response.headers.get("cache-control", "")


def _doctor_user(db, *, verified=False, specialty="unspecified", subspecialties=None):
    from app.models.user import User

    user = _add(db, User(role="doctor", is_active=True, full_name="Dr. Sign-in"))
    _add(
        db,
        Doctor(
            user_id=user.id,
            is_verified=verified,
            specialty=specialty,
            subspecialties=subspecialties,
            specialty_status="verified" if verified else "unconfirmed",
        ),
    )
    return user


class TestTheDoctorDeclaresAtSignIn:
    @pytest.mark.parametrize("key", sorted(NEW_KEYS))
    def test_put_profession_accepts_the_key_and_get_returns_it(self, db, key):
        user = _doctor_user(db)
        saved = eb_feed.declare_profession(
            data=eb_feed.DoctorProfessionIn(specialty=key, subspecialties=[]),
            current_user=user,
            db=db,
        )
        assert saved["status"] == "saved"
        assert saved["specialty"] == key

        profile = eb_feed.get_profession(current_user=user, db=db)
        assert profile["specialty"] == key
        assert profile["status"] == "pending"
        prefs = db.query(DoctorEBPreferences).one()
        assert prefs.specialty == key

    @pytest.mark.parametrize(
        ("sent", "key"),
        [
            ("Neurosurgeon", "neurosurgery"),
            ("Нейрохирург", "neurosurgery"),
            ("Travmatolog", "traumatology"),
        ],
    )
    def test_the_displayed_name_is_stored_as_the_key(self, db, sent, key):
        user = _doctor_user(db)
        saved = eb_feed.declare_profession(
            data=eb_feed.DoctorProfessionIn(specialty=sent), current_user=user, db=db
        )
        assert saved["specialty"] == key
        assert db.query(Doctor).one().specialty == key

    def test_a_neurologist_resaving_a_stored_neurosurgery_subspecialty_is_not_rejected(self, db):
        """Stored under the 28-key vocabulary; must not 422 after the split."""
        user = _doctor_user(
            db, verified=True, specialty="neurology", subspecialties=["neurosurgery"]
        )
        saved = eb_feed.declare_profession(
            data=eb_feed.DoctorProfessionIn(specialty="neurology", subspecialties=["neurosurgery"]),
            current_user=user,
            db=db,
        )
        assert saved["status"] == "saved"
        assert saved["specialty"] == "neurology"
        assert saved["subspecialties"] == ["neurosurgery"]


class TestTheSystemAdminAssigns:
    """Assignment is the system admin's (ADD-SPEC-010); a clinic admin is refused before any key check."""

    @pytest.mark.parametrize("key", sorted(NEW_KEYS))
    def test_assign_accepts_the_key(self, db, key):
        clinic = _clinic(db)
        doctor = _doctor(db, clinic.id, verified=True)
        result = admin.assign_doctor_specialty(
            doctor_user_id=doctor.id,
            payload=DoctorSpecialtyAssignRequest(specialty=key, subspecialties=[]),
            current_user=_system_admin(db),
            db=db,
        )
        assert result.specialty == key
        assert result.specialty_status == "verified"

    def test_traumatologist_may_list_orthopedics(self, db):
        clinic = _clinic(db)
        doctor = _doctor(db, clinic.id, verified=True)
        result = admin.assign_doctor_specialty(
            doctor_user_id=doctor.id,
            payload=DoctorSpecialtyAssignRequest(
                specialty="traumatology", subspecialties=["orthopedics"]
            ),
            current_user=_system_admin(db),
            db=db,
        )
        assert (result.specialty, result.subspecialties) == ("traumatology", ["orthopedics"])

    def test_the_422_allowed_list_names_every_key(self, db):
        from app.core.exception_handler import AppException

        clinic = _clinic(db)
        doctor = _doctor(db, clinic.id, verified=True)
        with pytest.raises(AppException) as exc:
            admin.assign_doctor_specialty(
                doctor_user_id=doctor.id,
                payload=DoctorSpecialtyAssignRequest(specialty="astrology"),
                current_user=_system_admin(db),
                db=db,
            )
        assert exc.value.details[0]["allowed"] == sorted(SPECIALTY_DOMAINS)

    def test_a_clinic_admin_is_refused_for_a_new_key_too(self, db):
        from app.core.exception_handler import AppException

        clinic = _clinic(db)
        doctor = _doctor(db, clinic.id, verified=True)
        with pytest.raises(AppException) as exc:
            clinic_admin.set_clinic_doctor_specialty(
                doctor_user_id=doctor.id,
                payload=DoctorSpecialtyAssignRequest(specialty="neurosurgery"),
                db=db,
                current_user=_clinic_admin(db),
                clinic_id=clinic.id,
            )
        assert exc.value.code == "SPECIALTY_CONFIRMED_BY_SYSTEM_ADMIN"
