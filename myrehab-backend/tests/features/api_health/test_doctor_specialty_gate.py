"""A doctor cannot use the workspace until a specialty is chosen, and the moment it is chosen they can.

User requirement (2026-09-17, ADD-SPEC-005): a doctor chooses the specialty at sign-in, and
"if the doctor accidentally skips the specialty selection, even after sign-in, the system
should immediately recall the doctor to choose it, or the doctor cannot go to the next step".

A web-only redirect is skippable: a deep link, a stale tab, a second tab or a direct API call
walks past it. The server is the authority. Before this, a doctor whose Doctor.specialty is
the "unspecified" placeholder received 200 from every doctor endpoint.

The contract proven here, end to end through the real app on Postgres:
- /auth/session-context reports specialty_required, so the client knows at sign-in;
- every other doctor request answers 428 SPECIALTY_REQUIRED;
- what the selection step itself needs stays open: auth (session, logout, language),
  the specialty list and the profession declaration;
- the same session is released on the very next request after the declaration;
- a doctor who already has a specialty is never stopped.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="doctor specialty gate journey requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "SpecGate123!"
NEW_DOCTOR, SEASONED_DOCTOR = "+998955100001", "+998955100002"
SLUG = "spec_gate"
DOCTOR_ROUTE = "/api/doctor/approvals"


@pytest.fixture
def world():
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()
    for phone, specialty in ((NEW_DOCTOR, "unspecified"), (SEASONED_DOCTOR, "cardiology")):
        user = User(role="doctor", is_active=True, hashed_password=get_password_hash(PWD))
        user.phone = phone
        user.full_name = "O-INT doctor"
        db.add(user)
        db.flush()
        db.add(Doctor(user_id=user.id, is_verified=True, specialty=specialty))
        db.add(DoctorClinicMembership(doctor_user_id=user.id, clinic_id=clinic.id, status="active"))
    db.commit()
    db.close()


def _session(phone):
    client = TestClient(app)
    response = client.post(
        "/api/auth/login",
        json={"phone": phone, "password": PWD},
        headers={"X-Clinic-Slug": SLUG},
    )
    assert response.status_code == 200, response.text[:200]
    client.cookies.clear()
    headers = {"Authorization": f"Bearer {_session_access_token(response)}", "X-Clinic-Slug": SLUG}
    return client, headers


def test_a_doctor_without_a_specialty_is_held_until_they_choose_one(world):
    client, headers = _session(NEW_DOCTOR)

    context = client.get("/api/auth/session-context", headers=headers)
    assert context.status_code == 200
    assert context.json()["specialty_required"] is True

    held = client.get(DOCTOR_ROUTE, headers=headers)
    assert held.status_code == 428, held.text[:200]
    assert held.json()["error"]["code"] == "SPECIALTY_REQUIRED"

    # Everything the selection step needs is open.
    assert client.get("/api/eb-feed/specialties", headers=headers).status_code == 200
    assert client.get("/api/eb-feed/profession", headers=headers).status_code == 200

    declared = client.put(
        "/api/eb-feed/profession", json={"specialty": "neurology"}, headers=headers
    )
    assert declared.status_code == 200, declared.text[:200]

    # Same session, next request: released.
    assert (
        client.get("/api/auth/session-context", headers=headers).json()["specialty_required"]
        is False
    )
    assert client.get(DOCTOR_ROUTE, headers=headers).status_code == 200

    # The first choice of an admin-verified doctor is recorded, not parked for review:
    # it was eb_feed.py `if doctor.is_verified and changed`, which treated the placeholder
    # "unspecified" as a specialty being changed, so the choice never reached the profile.
    profession = client.get("/api/eb-feed/profession", headers=headers).json()
    assert (profession["specialty"], profession["status"]) == ("neurology", "verified")
    assert profession["pending_change"] is None

    # Changing an existing real specialty still goes to clinic review, and does not re-hold.
    change = client.put(
        "/api/eb-feed/profession", json={"specialty": "cardiology"}, headers=headers
    )
    assert change.json()["status"] == "specialty_change_requires_review"
    assert client.get("/api/eb-feed/profession", headers=headers).json()["specialty"] == "neurology"
    assert client.get(DOCTOR_ROUTE, headers=headers).status_code == 200


def test_a_doctor_with_a_specialty_is_never_stopped(world):
    client, headers = _session(SEASONED_DOCTOR)
    assert (
        client.get("/api/auth/session-context", headers=headers).json()["specialty_required"]
        is False
    )
    assert client.get(DOCTOR_ROUTE, headers=headers).status_code == 200


def test_a_blank_or_placeholder_declaration_does_not_release_the_hold(world):
    client, headers = _session(NEW_DOCTOR)
    for placeholder in ("unspecified", "general", ""):
        response = client.put(
            "/api/eb-feed/profession", json={"specialty": placeholder}, headers=headers
        )
        assert response.status_code == 422, (placeholder, response.text[:200])
    assert client.get(DOCTOR_ROUTE, headers=headers).status_code == 428
