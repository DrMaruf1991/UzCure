"""`GET /api/caregivers/my/caregivers` must answer for ONE clinic.

The handler looked its patient up by `user_id` alone and took `.first()`. One
user holds a Patient row per clinic they are enrolled in, so the row that came
back was whichever the database volunteered — and the caregiver list returned
belonged to that row, not to the clinic the request was authenticated for.

It surfaced when this route was mounted on the mobile service: every sibling in
the same "/my" family filters `Patient.clinic_id`, and mounting the one that
does not would have put the weakest tenant scoping in the file on a phone.
"""

from types import SimpleNamespace

import pytest

from app.api.endpoints.caregivers import get_my_caregivers
from app.models.caregiver import CaregiverLink
from app.models.patient import Patient
# Patient eagerly loads its enrollment history, so reading one emits a second
# SELECT whether or not this test cares about it.
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    """A real session: the defect is which row `.first()` returns.

    A fake that records filter clauses would assert the query was *built* with a
    clinic predicate, which is the thing that was easy to get right. Two rows
    for one user is the only setup where the old code can be seen picking the
    wrong one.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    create_tables(engine, (
        Patient.__table__,
        PatientEnrollmentEvent.__table__,
        CaregiverLink.__table__,
    ))
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _enrol(session, *, patient_id, clinic_id, caregiver_name):
    session.add(Patient(id=patient_id, user_id=501, clinic_id=clinic_id))
    session.add(
        CaregiverLink(
            patient_id=patient_id,
            caregiver_name=caregiver_name,
            is_active=True,
        )
    )


@pytest.fixture
def enrolled_in_two_clinics(db):
    _enrol(db, patient_id=1, clinic_id=10, caregiver_name="Kamola")
    _enrol(db, patient_id=2, clinic_id=20, caregiver_name="Bahodir")
    db.commit()
    return SimpleNamespace(id=501, role="patient")


def test_only_the_authenticated_clinics_caregivers_come_back(db, enrolled_in_two_clinics):
    names = [c.caregiver_name for c in get_my_caregivers(db, enrolled_in_two_clinics, 10)]
    assert names == ["Kamola"]


def test_the_other_clinic_sees_its_own_and_not_the_first(db, enrolled_in_two_clinics):
    """Both directions, so a filter hard-coded to one clinic still fails."""
    names = [c.caregiver_name for c in get_my_caregivers(db, enrolled_in_two_clinics, 20)]
    assert names == ["Bahodir"]


def test_a_clinic_the_patient_is_not_enrolled_in_is_a_404_not_someone_elses_list(
    db, enrolled_in_two_clinics
):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as excinfo:
        get_my_caregivers(db, enrolled_in_two_clinics, 30)
    assert excinfo.value.status_code == 404


def test_a_non_patient_is_refused_before_any_lookup(db):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as excinfo:
        get_my_caregivers(db, SimpleNamespace(id=501, role="doctor"), 10)
    assert excinfo.value.status_code == 403
