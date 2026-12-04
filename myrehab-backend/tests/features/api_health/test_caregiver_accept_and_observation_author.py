"""Accepting a family invitation answers what happened, and a caregiver note says who wrote it.

Reproduced 2026-09-17 on the local tenant (request backend-o3-caregiver-accept-500-and-observation-
author, evidence D:/UzCureWork/evidence/opus-3/flows/flow005.json):

A. POST /api/caregivers/accept committed the acceptance and answered 500
   (ResponseValidationError: CaregiverActionResponse requires `status`, the handler returned
   {"message", "patient_id"}). The caregiver already had access; a retry got 400. The patient's
   own PATCH/DELETE /api/caregivers/my/caregivers/{id} had the same shape defect.
B. GET /api/caregivers/patient/{id}/observations dropped the author: a doctor could not tell which
   of two family members observed what.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="caregiver accept journey requires Postgres",
    ),
]

from datetime import date

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "CgAccept123!"
SLUG = "cg_accept"
PHONES = {
    "patient": "+998955400001",
    "daughter": "+998955400002",
    "son": "+998955400003",
    "doctor": "+998955400004",
}


@pytest.fixture
def world():
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.doctor_patient import DoctorPatient
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()
    users = {}
    for key, phone in PHONES.items():
        role = "caregiver" if key in ("daughter", "son") else key
        user = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        user.phone = phone
        user.full_name = f"CA {key}"
        db.add(user)
        db.flush()
        users[key] = user
    db.add(Doctor(user_id=users["doctor"].id, is_verified=True, specialty="neurology"))
    db.add(
        DoctorClinicMembership(
            doctor_user_id=users["doctor"].id, clinic_id=clinic.id, status="active"
        )
    )
    patient = Patient(
        clinic_id=clinic.id, user_id=users["patient"].id, enrollment_status="active", diagnosis="x"
    )
    db.add(patient)
    db.flush()
    db.add(
        DoctorPatient(
            doctor_id=users["doctor"].id,
            patient_id=patient.id,
            clinic_id=clinic.id,
            status="active",
        )
    )
    db.commit()
    ids = {"patient_id": patient.id}
    db.close()
    return ids


def _headers(key):
    client = TestClient(app)
    response = client.post(
        "/api/auth/login",
        json={"phone": PHONES[key], "password": PWD},
        headers={"X-Clinic-Slug": SLUG},
    )
    assert response.status_code == 200, f"login {key}: {response.text[:200]}"
    return {"Authorization": f"Bearer {_session_access_token(response)}", "X-Clinic-Slug": SLUG}


def _invite(client, patient, name, relation):
    response = client.post(
        "/api/patient/family-access",
        headers=patient,
        json={
            "name": name,
            "relation": relation,
            "permissions": {"progress": True, "observations": True},
        },
    )
    assert response.status_code == 201, response.text[:200]
    return response.json()["member"]["id"], response.json()["invite_token"]


def test_accepting_an_invitation_answers_accepted_and_a_retry_is_refused(world):
    client = TestClient(app)
    patient, daughter = _headers("patient"), _headers("daughter")
    link_id, token = _invite(client, patient, "Dilnoza", "qizi")

    accepted = client.post(f"/api/caregivers/accept?token={token}", headers=daughter)
    assert accepted.status_code == 200, accepted.text[:300]
    assert accepted.json() == {
        "status": "accepted",
        "message": "Invite accepted",
        "caregiver_id": link_id,
        "patient_id": world["patient_id"],
    }
    again = client.post(f"/api/caregivers/accept?token={token}", headers=daughter)
    assert again.status_code == 400, again.text[:200]


def test_the_patient_manages_a_caregiver_without_a_500(world):
    client = TestClient(app)
    patient = _headers("patient")
    link_id, _ = _invite(client, patient, "Dilnoza", "qizi")

    updated = client.patch(
        f"/api/caregivers/my/caregivers/{link_id}",
        headers=patient,
        json={"can_view_progress": False},
    )
    assert updated.status_code == 200, updated.text[:300]
    assert updated.json()["status"] == "updated" and updated.json()["caregiver_id"] == link_id

    removed = client.delete(f"/api/caregivers/my/caregivers/{link_id}", headers=patient)
    assert removed.status_code == 200, removed.text[:300]
    assert removed.json()["status"] == "removed"


def test_the_doctor_sees_who_wrote_each_observation(world):
    client = TestClient(app)
    patient = _headers("patient")
    pid = world["patient_id"]
    authors = {}
    for key, name, relation in (("daughter", "Dilnoza", "qizi"), ("son", "Bobur", "o'g'li")):
        link_id, token = _invite(client, patient, name, relation)
        headers = _headers(key)
        accepted = client.post(f"/api/caregivers/accept?token={token}", headers=headers)
        assert accepted.status_code == 200, accepted.text[:200]
        note = client.post(
            f"/api/caregivers/patient/{pid}/observations",
            headers=headers,
            json={"observation_date": date.today().isoformat(), "observation_text": f"by {name}"},
        )
        assert note.status_code == 201, note.text[:200]
        authors[f"by {name}"] = (link_id, name, relation, headers)

    rows = client.get(f"/api/caregivers/patient/{pid}/observations", headers=_headers("doctor"))
    assert rows.status_code == 200, rows.text[:200]
    assert len(rows.json()) == 2
    for row in rows.json():
        link_id, name, relation, _ = authors[row["observation_text"]]
        assert row["caregiver_link_id"] == link_id
        assert row["caregiver_name"] == name
        assert row["relation"] == relation

    # A caregiver reading the notes learns which are theirs, not the other family member's name.
    link_id, name, relation, daughter = authors["by Dilnoza"]
    rows = client.get(f"/api/caregivers/patient/{pid}/observations", headers=daughter).json()
    mine = {row["observation_text"]: row for row in rows}
    assert mine["by Dilnoza"]["caregiver_name"] == "Dilnoza"
    assert mine["by Dilnoza"]["is_mine"] is True
    assert mine["by Bobur"]["is_mine"] is False
    assert mine["by Bobur"]["caregiver_name"] is None
    assert mine["by Bobur"]["caregiver_link_id"] is None
