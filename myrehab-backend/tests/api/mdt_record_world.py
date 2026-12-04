"""Rows for the MDT record tests: the patient's clinic, an outside clinic, and one
doctor for each rule. PostgreSQL only (the chart's tables and the hash-chained
audit_logs). Rows are flushed parent-first: SQLAlchemy does not order inserts by
a bare ForeignKey."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import count
from types import SimpleNamespace

from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.mdt import MdtMeeting, MdtMember, MdtTeam
from app.models.mdt_coordination import MdtCaseAccessRequest, MdtCaseConference, MdtCaseInvitation
from app.models.patient import Patient
from app.models.user import User

_seq = count(1)


@dataclass
class World:
    clinic: int
    outside_clinic: int
    owner: int       # requesting doctor, assigned to the patient, host of the call
    colleague: int   # same clinic, invitation accepted
    outside: int     # outside clinic, invitation accepted, approval full_case
    stranger: int    # same clinic, no relation to the case
    patient: int     # "Aziz Karimov"
    other_patient: int
    session: int
    meeting: int
    approval: int


def build_world(db) -> World:
    n = next(_seq)
    clinic = Clinic(name="MDT Clinic", slug=f"mdt-clinic-{n}")
    outside_clinic = Clinic(name="Specialist Hospital", slug=f"mdt-outside-{n}")
    db.add_all([clinic, outside_clinic])
    db.flush()

    def doctor(name: str, clinic_id: int) -> int:
        user = User(role="doctor", is_active=True)
        user.full_name = name
        db.add(user)
        db.flush()
        db.add(Doctor(user_id=user.id, specialty="neurology", is_verified=True))
        db.add(DoctorClinicMembership(doctor_user_id=user.id, clinic_id=clinic_id, status="active",
                                      is_primary_membership=True))
        db.flush()
        return user.id

    owner = doctor("Dr Owner", clinic.id)
    colleague = doctor("Dr Colleague", clinic.id)
    outside = doctor("Dr Outside", outside_clinic.id)
    stranger = doctor("Dr Stranger", clinic.id)

    def patient(name: str) -> int:
        user = User(role="patient")
        user.full_name = name
        db.add(user)
        db.flush()
        row = Patient(clinic_id=clinic.id, user_id=user.id)
        db.add(row)
        db.flush()
        return row.id

    p1, p2 = patient("Aziz Karimov"), patient("Other Patient")
    db.add(DoctorPatient(doctor_id=owner, patient_id=p1, clinic_id=clinic.id, status="active"))
    team = MdtTeam(patient_id=p1, clinic_id=clinic.id, team_name="MDT", lead_doctor_id=owner, is_active=True)
    db.add(team)
    db.flush()
    # As _get_or_create_mdt_team does: the lead is the team's first member.
    db.add(MdtMember(team_id=team.id, user_id=owner, name="Lead", role="physician", specialty="Lead Physician",
                     is_active=True))
    start = datetime.now(timezone.utc) + timedelta(minutes=5)
    meeting = MdtMeeting(team_id=team.id, meeting_date=start, meeting_type="case_review", status="scheduled",
                         created_by=owner)
    db.add(meeting)
    db.flush()
    session = MdtCaseConference(
        patient_id=p1, clinic_id=clinic.id, team_id=team.id, mdt_meeting_id=meeting.id,
        requesting_doctor_id=owner, owning_doctor_id=owner, source_scope="assigned",
        conference_type="case_review", status="scheduled", scheduled_start=start,
        privacy_level="full_case", question="Can intensity safely increase?",
    )
    db.add(session)
    db.flush()
    for uid in (colleague, outside):
        db.add(MdtCaseInvitation(session_id=session.id, invited_user_id=uid, invited_by=owner,
                                 status="accepted", channel="in_app"))
    now = datetime.now(timezone.utc)
    approval = MdtCaseAccessRequest(
        patient_id=p1, resolved_patient_id=p1, requesting_doctor_id=outside,
        requesting_clinic_id=outside_clinic.id, owning_doctor_id=owner, owning_clinic_id=clinic.id,
        requested_scope="full_case", approved_scope="full_case", status="approved",
        decided_at=now, approved_until=now + timedelta(days=7), reason="Neurology view",
    )
    db.add(approval)
    db.flush()
    return World(
        clinic=clinic.id, outside_clinic=outside_clinic.id, owner=owner, colleague=colleague,
        outside=outside, stranger=stranger, patient=p1, other_patient=p2, session=session.id,
        meeting=meeting.id, approval=approval.id,
    )


def make_client():
    """The MDT router alone, with the caller switchable per request."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.deps import get_current_clinic_id, require_verified_doctor
    from app.api.endpoints.mdt_coordination import router
    from app.db.database import SessionLocal, get_db

    identity = {"id": None, "clinic": None, "name": "Doctor"}

    def _db():
        session = SessionLocal()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(router, prefix="/api/mdt")
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(
        id=identity["id"], role="doctor", full_name=identity["name"]
    )
    app.dependency_overrides[get_current_clinic_id] = lambda: identity["clinic"]
    client = TestClient(app)

    def as_doctor(user_id: int, clinic_id: int, name: str = "Doctor") -> None:
        identity.update(id=user_id, clinic=clinic_id, name=name)

    client.as_doctor = as_doctor
    return client
