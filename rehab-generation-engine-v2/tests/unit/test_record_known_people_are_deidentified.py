"""OM-103: names of people around the patient that the record knows are withheld from the case text.

`phi_deid` matched unlabelled names only through `known_identifiers`, and the worker passed the patient's
own name alone. A caregiver the record links to the patient ("her son Rustamjon drives her") went to the
provider by name; the module promised an NER pass that never existed. The worker now passes every name the
record holds for the patient (patient + linked caregivers, stored name and account name). Real ORM tables
on SQLite (encrypted columns included), the real de-identifier. A name the record does not hold is the
stated residual, pinned below so it cannot silently be claimed covered.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.phi_deid import deidentify
from app.features.plan_generation.jobs import worker

CASE = (
    "Patient has right knee pain after a fall. Her son Rustamjon drives her to sessions; "
    "Rustamjonga mashqlarni ko'rsatish kerak. Daughter-in-law Dilfuza helps at home. "
    "Neighbour Bahodir visits."
)


@pytest.fixture()
def db():
    import app.models  # noqa: F401
    from app.db.database import Base
    from app.models.caregiver import CaregiverLink
    from app.models.patient import Patient
    from app.models.user import User

    engine = create_engine("sqlite://")
    from tests.conftest_sqlite_helper import create_all_sqlite_safe

    create_all_sqlite_safe(engine, Base)
    session = sessionmaker(bind=engine)()
    patient_user = User(role="patient", full_name="Zarina Karimova", hashed_password="x")
    son = User(role="caregiver", full_name="Rustamjon Karimov", hashed_password="x")
    stranger = User(role="caregiver", full_name="Otabek Other", hashed_password="x")
    session.add_all([patient_user, son, stranger])
    session.flush()
    patient = Patient(user_id=patient_user.id, clinic_id=1)
    other = Patient(user_id=stranger.id, clinic_id=1)
    session.add_all([patient, other])
    session.flush()
    session.add_all(
        [
            CaregiverLink(patient_id=patient.id, caregiver_user_id=son.id, caregiver_name="Rustamjon"),
            CaregiverLink(patient_id=patient.id, caregiver_name="Dilfuza Karimova"),
            CaregiverLink(patient_id=other.id, caregiver_name="Otabek Other"),
        ]
    )
    session.commit()
    yield session, patient.id
    session.close()


def test_the_worker_reads_every_name_the_record_holds_for_the_patient(db):
    session, patient_id = db
    names = worker._patient_known_identifiers(session, patient_id, 1)
    assert set(names) == {"Zarina Karimova", "Rustamjon Karimov", "Rustamjon", "Dilfuza Karimova"}
    assert worker._patient_known_identifiers(session, patient_id, 2) == ()  # another clinic


def test_linked_caregivers_are_withheld_from_the_case_even_inflected(db):
    session, patient_id = db
    out = deidentify(CASE, known_identifiers=worker._patient_known_identifiers(session, patient_id, 1))
    assert "Rustamjon" not in out and "Dilfuza" not in out
    assert "right knee pain" in out


def test_a_name_the_record_does_not_hold_is_the_stated_residual(db):
    session, patient_id = db
    out = deidentify(CASE, known_identifiers=worker._patient_known_identifiers(session, patient_id, 1))
    assert "Bahodir" in out  # no NER pass exists; phi_deid says so instead of promising one
