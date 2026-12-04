"""The system admin confirms a doctor's specialty — automatically when the doctor is ready — not the clinic admin.

User requirement ADD-SPEC-010 (2026-09-17): "the system admin confirms the specialty
automatically, not the clinic admin; doctors are already registered in that clinic, but
better the system admin confirms once the clinic approves the doctor and when the clinic
is integrated in UzCure."

Contract proven on Postgres through the real app:
- a clinic admin cannot assign or review a doctor's specialty (403);
- the system admin can assign it and review a requested change under /api/admin;
- a chosen specialty is confirmed automatically, under system-admin authority, once the
  doctor is verified by the system admin, the clinic has approved the membership and the
  clinic is active in UzCure; until then it stays pending, and it becomes confirmed on the
  doctor's next request after the last condition turns true, whichever path turned it.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os
from datetime import date, timedelta

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="specialty confirmation authority journey requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "SpecAuth123!"
SLUG = "spec_auth"
DOCTOR, NEW_DOCTOR, CLINIC_ADMIN, SYSTEM_ADMIN = (
    "+998955200001",
    "+998955200002",
    "+998955200003",
    "+998955200004",
)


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

    def user(phone, role):
        row = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        row.phone = phone
        row.full_name = f"O-INT {role}"
        db.add(row)
        db.flush()
        return row

    system_admin = user(SYSTEM_ADMIN, "admin")
    doctor = user(DOCTOR, "doctor")
    db.add(
        Doctor(
            user_id=doctor.id,
            is_verified=True,
            verified_by_user_id=system_admin.id,
            specialty="neurology",
            specialty_status="verified",
        )
    )
    db.add(DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic.id, status="active"))
    new_doctor = user(NEW_DOCTOR, "doctor")
    db.add(Doctor(user_id=new_doctor.id, is_verified=False))
    db.add(
        DoctorClinicMembership(doctor_user_id=new_doctor.id, clinic_id=clinic.id, status="active")
    )
    admin = user(CLINIC_ADMIN, "clinic_admin")
    db.add(DoctorClinicMembership(doctor_user_id=admin.id, clinic_id=clinic.id, status="active"))
    db.commit()
    ids = {"clinic": clinic.id, "doctor": doctor.id, "new_doctor": new_doctor.id}
    db.close()
    return ids


def _session(phone):
    client = TestClient(app)
    response = client.post(
        "/api/auth/login", json={"phone": phone, "password": PWD}, headers={"X-Clinic-Slug": SLUG}
    )
    assert response.status_code == 200, (phone, response.text[:200])
    client.cookies.clear()
    return client, {
        "Authorization": f"Bearer {_session_access_token(response)}",
        "X-Clinic-Slug": SLUG,
    }


def _profession(phone):
    client, headers = _session(phone)
    return client.get("/api/eb-feed/profession", headers=headers).json()


def test_a_clinic_admin_cannot_assign_or_review_a_specialty(world):
    client, headers = _session(CLINIC_ADMIN)
    doctor = world["doctor"]
    assign = client.put(
        f"/api/clinic/doctors/{doctor}/specialty", json={"specialty": "cardiology"}, headers=headers
    )
    assert assign.status_code == 403, assign.text[:200]
    assert assign.json()["error"]["code"] == "SPECIALTY_CONFIRMED_BY_SYSTEM_ADMIN"
    review = client.post(
        f"/api/clinic/doctors/{doctor}/specialty/review", json={"approve": True}, headers=headers
    )
    assert review.status_code == 403, review.text[:200]
    assert _profession(DOCTOR)["specialty"] == "neurology"


def test_the_system_admin_reviews_a_requested_change_and_can_assign(world):
    doctor_client, doctor_headers = _session(DOCTOR)
    change = doctor_client.put(
        "/api/eb-feed/profession", json={"specialty": "cardiology"}, headers=doctor_headers
    )
    assert change.json()["status"] == "specialty_change_requires_review"

    admin, admin_headers = _session(SYSTEM_ADMIN)
    doctor = world["doctor"]
    approved = admin.post(
        f"/api/admin/doctors/{doctor}/specialty/review",
        json={"approve": True},
        headers=admin_headers,
    )
    assert approved.status_code == 200, approved.text[:200]
    assert (approved.json()["specialty"], approved.json()["specialty_status"]) == (
        "cardiology",
        "verified",
    )

    assigned = admin.put(
        f"/api/admin/doctors/{doctor}/specialty",
        json={"specialty": "rheumatology"},
        headers=admin_headers,
    )
    assert assigned.status_code == 200, assigned.text[:200]
    assert _profession(DOCTOR)["specialty"] == "rheumatology"


def test_a_choice_waits_for_system_admin_verification_then_confirms_itself(world):
    client, headers = _session(NEW_DOCTOR)
    declared = client.put(
        "/api/eb-feed/profession", json={"specialty": "neurology"}, headers=headers
    )
    assert declared.status_code == 200, declared.text[:200]
    assert _profession(NEW_DOCTOR)["status"] == "pending"

    admin, admin_headers = _session(SYSTEM_ADMIN)
    verified = admin.post(
        "/api/admin/doctors/verify",
        json={
            "doctor_user_id": world["new_doctor"],
            "approve": True,
            "license_number": "O-INT-LIC-1",
            "license_expires_at": str(date.today() + timedelta(days=365)),
        },
        headers=admin_headers,
    )
    assert verified.status_code == 200, verified.text[:200]
    assert _profession(NEW_DOCTOR)["status"] == "verified"


@pytest.mark.parametrize("missing", ["membership", "clinic"])
def test_confirmation_waits_for_clinic_approval_and_integration(world, missing):
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor, DoctorSpecialtyAudit
    from app.models.doctor_clinic_membership import DoctorClinicMembership

    db = SessionLocal()
    doctor = db.query(Doctor).filter(Doctor.user_id == world["new_doctor"]).one()
    doctor.is_verified = True
    doctor.specialty, doctor.specialty_status = "neurology", "pending"
    membership = (
        db.query(DoctorClinicMembership)
        .filter(DoctorClinicMembership.doctor_user_id == world["new_doctor"])
        .one()
    )
    clinic = db.query(Clinic).filter(Clinic.id == world["clinic"]).one()
    if missing == "membership":
        membership.status = "invited"
    else:
        clinic.is_active = False
    db.commit()

    from app.services.doctor_specialty import reconcile_specialty_confirmation

    reconcile_specialty_confirmation(db, doctor)
    db.commit()
    assert doctor.specialty_status == "pending"

    if missing == "membership":
        membership.status = "active"
    else:
        clinic.is_active = True
    db.commit()

    # The doctor's next request confirms it, whichever path approved the last condition.
    assert _profession(NEW_DOCTOR)["status"] == "verified"
    db.expire_all()
    audit = (
        db.query(DoctorSpecialtyAudit)
        .filter(DoctorSpecialtyAudit.doctor_id == doctor.id)
        .order_by(DoctorSpecialtyAudit.id.desc())
        .first()
    )
    assert audit.reason == "auto_confirmed_by_system_admin_policy"
    db.close()


def test_the_system_admin_sees_who_asked_for_a_change_and_what_they_asked_for(world):
    doctor_client, doctor_headers = _session(DOCTOR)
    doctor_client.put(
        "/api/eb-feed/profession",
        json={"specialty": "cardiology", "subspecialties": ["electrophysiology"]},
        headers=doctor_headers,
    )
    admin, admin_headers = _session(SYSTEM_ADMIN)
    doctor = world["doctor"]

    listed = admin.get("/api/admin/doctors/verified?limit=50", headers=admin_headers).json()
    row = next(d for d in listed["doctors"] if d["doctor_user_id"] == doctor)
    assert row["specialty_status"] == "verified"
    assert row["pending_specialty_change"]["specialty"] == "cardiology"
    assert row["pending_specialty_change"]["subspecialties"] == ["electrophysiology"]
    assert row["pending_specialty_change"]["requested_at"]

    detail = admin.get(f"/api/admin/doctors/{row['doctor_id']}", headers=admin_headers).json()
    assert detail["specialty_status"] == "verified"
    assert detail["pending_specialty_change"]["specialty"] == "cardiology"

    queue = admin.get("/api/admin/doctors/specialty-reviews", headers=admin_headers)
    assert queue.status_code == 200, queue.text[:200]
    assert [d["doctor_user_id"] for d in queue.json()["doctors"]] == [doctor]

    admin.post(
        f"/api/admin/doctors/{doctor}/specialty/review",
        json={"approve": True},
        headers=admin_headers,
    )
    assert (
        admin.get("/api/admin/doctors/specialty-reviews", headers=admin_headers).json()["doctors"]
        == []
    )
    listed = admin.get("/api/admin/doctors/verified?limit=50", headers=admin_headers).json()
    row = next(d for d in listed["doctors"] if d["doctor_user_id"] == doctor)
    assert row["pending_specialty_change"] is None
