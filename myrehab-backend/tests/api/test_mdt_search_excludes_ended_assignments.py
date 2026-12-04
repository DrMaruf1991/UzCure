"""MDT patient search must return patients a doctor ACTIVELY treats.

DETECTED ON PRODUCTION, NOT BY A UNIT TEST
------------------------------------------
`GET /health` reported `status: degraded` with

    assignment_guard: observed=52227 guarded=52226 unguarded=1 ok=False

and the one unguarded statement was:

    WHERE doctor_patient.doctor_id = %(doctor_id)s
      AND doctor_patient.clinic_id = %(clinic_id)s
      AND patients.enrollment_status = %(enrollment_status)s
    ORDER BY patients.id DESC LIMIT %(param)s

That is `search_mdt_patients`. Its own docstring says "RBAC: assigned patients
for doctor in current clinic", but it hand-copied a partial predicate:
doctor + clinic + the PATIENT's enrollment status, and NOTHING about whether the
ASSIGNMENT is still live. It does not filter `status` at all, so an assignment
that has ended or been paused still matches.

Note on the exact mechanism: the CHECK constraint
`ck_doctor_patient_active_episode_open` ("status <> 'active' OR episode_ended_at
IS NULL") already makes the legacy "active row with a closed episode" shape
impossible to create. So the live exposure here is not that shape -- it is the
plain absence of any status filter, which lets `ended` and `paused` assignments
through.

This is the exact drift `active_assignment_filter` was created to end, and this
site is NOT in the reviewed allowlist in
tests/api/test_deliberately_unguarded_assignment_queries.py -- the five entries
there are admin lifetime counters, the seed script, a conditionally-guarded
service helper and _load_owned_message. This one was simply missed.

WHY IT MATTERS EVEN THOUGH THE LABEL CARRIES NO NAME
----------------------------------------------------
The response is {patient_id, label "Patient #id", clinic_id}. No PHI in the
label -- but this is the DISCOVERY step for MDT session creation, and it is an
authorization scope that claims to list "assigned patients". A scope that
answers with patients the caller no longer treats is wrong regardless of how
much it prints, and the next feature to trust it inherits the defect.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.db.database import get_db
from app.main import app
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.user import User
from tests.fixture_schema import create_tables, drop_tables

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

TABLES = [
    Clinic.__table__,
    User.__table__,
    Doctor.__table__,
    DoctorReview.__table__,
    Patient.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
    PatientEnrollmentEvent.__table__,
]

CLINIC = 1
DOCTOR_USER = 10
STILL_TREATING = 100
EPISODE_ENDED = 200
ASSIGNMENT_INACTIVE = 300


@pytest.fixture
def db_session():
    create_tables(engine, TABLES)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        drop_tables(engine, TABLES)


@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    def override_clinic():
        return CLINIC

    def override_user():
        return SimpleNamespace(id=DOCTOR_USER, role="doctor", is_active=True, full_name="Dr Test")

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_clinic_id] = override_clinic
    app.dependency_overrides[get_current_user] = override_user
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def seeded(db_session):
    db = db_session
    db.add(Clinic(id=CLINIC, name="Test Clinic", slug="test-clinic", is_active=True))
    db.add(User(id=DOCTOR_USER, phone="+998900000010", role="doctor", is_active=True))
    db.add(Doctor(user_id=DOCTOR_USER, is_verified=True))
    for pid in (STILL_TREATING, EPISODE_ENDED, ASSIGNMENT_INACTIVE):
        db.add(Patient(id=pid, clinic_id=CLINIC, enrollment_status="active"))
    db.flush()

    # Live assignment -- must be visible.
    db.add(
        DoctorPatient(
            doctor_id=DOCTOR_USER, patient_id=STILL_TREATING, clinic_id=CLINIC, status="active"
        )
    )
    # Discharged: the episode closed and the status moved off 'active'
    # together, which is the only shape the CHECK constraint permits.
    db.add(
        DoctorPatient(
            doctor_id=DOCTOR_USER,
            patient_id=EPISODE_ENDED,
            clinic_id=CLINIC,
            status="ended",
            episode_ended_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
    )
    # Paused: not a live treatment relationship either.
    db.add(
        DoctorPatient(
            doctor_id=DOCTOR_USER, patient_id=ASSIGNMENT_INACTIVE, clinic_id=CLINIC, status="paused"
        )
    )
    db.flush()
    return db


def _search(client):
    r = client.get("/api/mdt/patients/search")
    assert r.status_code == 200, r.text
    return {row["patient_id"] for row in r.json()["results"]}


def test_a_doctor_still_finds_the_patient_they_treat(client, seeded):
    """The fix must not break the endpoint's actual purpose."""
    assert STILL_TREATING in _search(client)


def test_a_discharged_episode_disappears_from_the_search(client, seeded):
    """Discharge is exactly where access must stop."""
    assert EPISODE_ENDED not in _search(client), (
        "a doctor whose episode with this patient ended still found them; "
        "the scope claims to list assigned patients"
    )


def test_a_paused_assignment_disappears_from_the_search(client, seeded):
    """Paused is not a live treatment relationship."""
    assert ASSIGNMENT_INACTIVE not in _search(client)


def test_the_endpoint_uses_the_shared_predicate():
    """House convention: the ONE definition, not a hand-copied partial.

    Pinned structurally as well as behaviourally, because the behavioural tests
    above would still pass if someone re-hand-copied the same conditions -- and
    hand-copies are precisely what drifted last time.
    """
    import inspect

    from app.api.endpoints import mdt_coordination

    src = inspect.getsource(mdt_coordination.search_mdt_patients)
    assert "active_assignment_filter" in src, (
        "search_mdt_patients must use active_assignment_filter, not a partial copy"
    )
