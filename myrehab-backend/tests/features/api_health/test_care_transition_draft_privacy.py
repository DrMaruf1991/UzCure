"""A handover the sender has not sent is nobody else's business.

Reproduced 2026-09-17 on the local tenant (request backend-o3-handover-draft-readable-and-
territory-state, evidence D:/UzCureWork/evidence/opus-3/flows/flow006.json): a GP of the
addressed organisation read a DRAFT packet's full clinical content (medications, restrictions,
red flags, family contact) through GET /api/care-transitions/{id} before any send, while the
inbox correctly hid it.

Root: care_transition_api._may_read returned True whenever service.may_acknowledge (membership
of the receiving organisation) held, and otherwise whenever assert_patient_access passed. Neither
looked at whether the packet had been released; list_for_patient likewise listed drafts to every
patient-access holder.

Contract proven here, through the real app on Postgres:
- an unreleased packet (never sent: draft, or a draft superseded or cancelled before sending) is
  readable and listed only on the author side, i.e. whoever may send/amend/cancel it (doctor or
  admin holding the patient); anyone else gets 404 on read and does not see it listed;
- once sent, the receiver reads it (unchanged), including after it is superseded or cancelled;
- acknowledging a draft is refused and changes nothing.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="care transition draft privacy journey requires Postgres",
    ),
]

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "Handover123!"
SLUG = "ct_draft"
PHONES = {
    "doctor": "+998955300001",
    "gp": "+998955300002",
    "caregiver": "+998955300003",
}


@pytest.fixture
def world():
    from app.models.caregiver import CaregiverLink
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.doctor_patient import DoctorPatient
    from app.models.patient import Patient
    from app.models.territory import (
        CareOrganization,
        CareOrganizationMember,
        Territory,
        TerritoryLevel,
    )
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()
    users = {}
    for role, phone in PHONES.items():
        user = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        user.phone = phone
        user.full_name = f"CT {role}"
        db.add(user)
        db.flush()
        users[role] = user
    doctor = users["doctor"]
    db.add(Doctor(user_id=doctor.id, is_verified=True, specialty="neurology"))
    db.add(DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic.id, status="active"))
    patient_user = User(role="patient", is_active=True)
    patient_user.phone = "+998955300009"
    patient_user.full_name = "CT patient"
    db.add(patient_user)
    db.flush()
    patient = Patient(
        clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active", diagnosis="x"
    )
    db.add(patient)
    db.flush()
    db.add(
        DoctorPatient(
            doctor_id=doctor.id, patient_id=patient.id, clinic_id=clinic.id, status="active"
        )
    )
    db.add(
        CaregiverLink(
            patient_id=patient.id,
            caregiver_user_id=users["caregiver"].id,
            caregiver_name="CG",
            relation_type="family",
            is_active=True,
            accepted_at=datetime.now(timezone.utc),
        )
    )
    level = TerritoryLevel(code=f"{SLUG}_lvl", label="lvl", depth=98, is_reportable=False)
    db.add(level)
    db.flush()
    territory = Territory(
        code=f"{SLUG}_t", name="t", level_id=level.id, settlement_type="rural", is_active=True
    )
    db.add(territory)
    db.flush()
    org = CareOrganization(
        code=f"{SLUG}_org",
        name="practice",
        territory_id=territory.id,
        org_type="family_practice",
        is_active=True,
    )
    db.add(org)
    db.flush()
    db.add(
        CareOrganizationMember(
            organization_id=org.id, user_id=users["gp"].id, member_role="gp", is_active=True
        )
    )
    db.commit()
    ids = {"patient_id": patient.id, "org_id": org.id}
    db.close()
    return ids


def _headers(role):
    client = TestClient(app)
    response = client.post(
        "/api/auth/login",
        json={"phone": PHONES[role], "password": PWD},
        headers={"X-Clinic-Slug": SLUG},
    )
    assert response.status_code == 200, f"login {role}: {response.text[:200]}"
    return {"Authorization": f"Bearer {_session_access_token(response)}", "X-Clinic-Slug": SLUG}


def _packet_body(world):
    from app.models.care_transition import SECTION_KEYS

    states = {key: "none_confirmed" for key in SECTION_KEYS}
    states["red_flags"] = "present"
    return {
        "patient_id": world["patient_id"],
        "transition_type": "specialist_to_gp",
        "receiver_org_id": world["org_id"],
        "section_states": states,
        "content": {"red_flags": ["DRAFT-ONLY chest pain at rest"]},
    }


def _listed_ids(client, headers, patient_id):
    response = client.get(f"/api/care-transitions/patient/{patient_id}", headers=headers)
    assert response.status_code == 200, response.text[:200]
    return {row["id"] for row in response.json()["packets"]}


def test_nobody_but_the_author_side_sees_an_unsent_handover(world):
    client = TestClient(app)
    doctor, gp, caregiver = _headers("doctor"), _headers("gp"), _headers("caregiver")

    created = client.post("/api/care-transitions", headers=doctor, json=_packet_body(world))
    assert created.status_code == 201, created.text[:200]
    draft_id = created.json()["id"]

    # Author side reads and lists the draft.
    own = client.get(f"/api/care-transitions/{draft_id}", headers=doctor)
    assert own.status_code == 200 and "DRAFT-ONLY" in own.text
    assert draft_id in _listed_ids(client, doctor, world["patient_id"])

    # The addressed receiver and a patient-access holder do not.
    for headers in (gp, caregiver):
        read = client.get(f"/api/care-transitions/{draft_id}", headers=headers)
        assert read.status_code == 404, read.text[:200]
        assert "DRAFT-ONLY" not in read.text
    assert draft_id not in _listed_ids(client, caregiver, world["patient_id"])

    # Acknowledging a draft is refused and changes nothing.
    ack = client.post(f"/api/care-transitions/{draft_id}/acknowledge", headers=gp, json={})
    assert ack.status_code in (403, 404), ack.text[:200]
    assert client.get(f"/api/care-transitions/{draft_id}", headers=doctor).json()["status"] == (
        "draft"
    )

    # A draft amended before it was ever sent (superseded, never released) stays private.
    amended = client.post(
        f"/api/care-transitions/{draft_id}/amend",
        headers=doctor,
        json={k: v for k, v in _packet_body(world).items() if k in ("section_states", "content")},
    )
    assert amended.status_code == 201, amended.text[:200]
    assert client.get(f"/api/care-transitions/{draft_id}", headers=gp).status_code == 404

    # Released: the receiver reads it, acknowledges it, and still reads it.
    successor_id = amended.json()["id"]
    assert (
        client.post(f"/api/care-transitions/{successor_id}/send", headers=doctor).status_code == 200
    )
    released = client.get(f"/api/care-transitions/{successor_id}", headers=gp)
    assert released.status_code == 200 and "DRAFT-ONLY" in released.text
    assert successor_id in _listed_ids(client, caregiver, world["patient_id"])
    assert draft_id not in _listed_ids(client, caregiver, world["patient_id"])
    ack = client.post(f"/api/care-transitions/{successor_id}/acknowledge", headers=gp, json={})
    assert ack.status_code == 200, ack.text[:200]
    assert client.get(f"/api/care-transitions/{successor_id}", headers=gp).status_code == 200


def test_a_sent_then_withdrawn_handover_stays_readable_to_its_receiver(world):
    client = TestClient(app)
    doctor, gp = _headers("doctor"), _headers("gp")
    packet_id = client.post(
        "/api/care-transitions", headers=doctor, json=_packet_body(world)
    ).json()["id"]
    assert client.post(f"/api/care-transitions/{packet_id}/send", headers=doctor).status_code == 200
    cancelled = client.post(
        f"/api/care-transitions/{packet_id}/cancel", headers=doctor, json={"reason": "wrong team"}
    )
    assert cancelled.status_code == 200, cancelled.text[:200]
    # The receiver already had it; they must be able to see that it was withdrawn.
    read = client.get(f"/api/care-transitions/{packet_id}", headers=gp)
    assert read.status_code == 200 and read.json()["status"] == "cancelled"
