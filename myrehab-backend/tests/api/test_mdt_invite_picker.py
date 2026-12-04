"""The invite picker, participant labels and the upcoming list an MDT with outside doctors needs."""

import os
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="shares the PostgreSQL MDT fixtures",
    ),
]

from app.db.database import SessionLocal
from app.models.mdt_coordination import MdtCaseAccessRequest, MdtCaseConference
from tests.api.mdt_record_world import build_world, make_client


@pytest.fixture
def world():
    db = SessionLocal()
    try:
        w = build_world(db)
        db.commit()
        return w
    finally:
        db.close()


def _doctors(client, **params):
    return {d["user_id"]: d for d in client.get("/api/mdt/eligible-doctors", params=params).json()["doctors"]}


def test_the_picker_lists_an_outside_doctor_approved_for_this_patient(world):
    client = make_client()
    client.as_doctor(world.owner, world.clinic, "Dr Owner")
    doctors = _doctors(client, patient_id=world.patient)

    assert doctors[world.outside]["clinic_name"] == "Specialist Hospital"
    assert doctors[world.outside]["access_scope"] == "full_case"
    assert {world.colleague, world.stranger} <= set(doctors)


def test_without_a_patient_the_picker_is_the_clinic_alone(world):
    client = make_client()
    client.as_doctor(world.owner, world.clinic, "Dr Owner")
    assert world.outside not in _doctors(client)


def test_a_doctor_not_treating_the_patient_learns_of_no_outside_approval(world):
    client = make_client()
    client.as_doctor(world.stranger, world.clinic, "Dr Stranger")
    assert world.outside not in _doctors(client, patient_id=world.patient)


def test_an_expired_approval_leaves_the_picker(world):
    db = SessionLocal()
    db.get(MdtCaseAccessRequest, world.approval).approved_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    db.close()
    client = make_client()
    client.as_doctor(world.owner, world.clinic, "Dr Owner")
    assert world.outside not in _doctors(client, patient_id=world.patient)


def test_participants_carry_their_names_and_clinics(world):
    client = make_client()
    client.as_doctor(world.owner, world.clinic, "Dr Owner")
    invitations = client.get(f"/api/mdt/sessions/{world.session}").json()["session"]["invitations"]

    assert sorted((i["name"], i["clinic_name"]) for i in invitations) == [
        ("Dr Colleague", "MDT Clinic"),
        ("Dr Outside", "Specialist Hospital"),
    ]


def test_the_dashboard_lists_upcoming_open_cases(world):
    db = SessionLocal()
    now = datetime.now(timezone.utc)
    db.get(MdtCaseConference, world.session).scheduled_start = now + timedelta(days=3)
    closed = MdtCaseConference(
        patient_id=world.patient, clinic_id=world.clinic, requesting_doctor_id=world.owner,
        source_scope="assigned", conference_type="case_review", status="completed",
        scheduled_start=now + timedelta(days=4), closed_at=now,
    )
    db.add(closed)
    db.commit()
    closed_id = closed.id
    db.close()
    client = make_client()
    client.as_doctor(world.owner, world.clinic, "Dr Owner")
    upcoming = [s["session_id"] for s in client.get("/api/mdt/dashboard").json()["upcoming_meetings"]]

    assert world.session in upcoming
    assert closed_id not in upcoming
