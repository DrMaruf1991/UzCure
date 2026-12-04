"""Shared Postgres world for the specialty-authority review journeys (not collected: leading _).

One active clinic, a system admin, and doctors whose verification, membership and
specialty state each journey sets explicitly. Logins go through the real /api/auth/login.
"""

from __future__ import annotations

from tests.session_cookies import access_token as _session_access_token
import threading

from fastapi.testclient import TestClient
from sqlalchemy import event

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "SpecReview123!"
SLUG = "spec_review"
SYSTEM_ADMIN = "+998955300001"


def build_world(doctors: dict[str, dict]) -> dict:
    """Create the clinic, the system admin and each doctor; return their user ids.

    doctors: phone -> {"verified": bool, "membership": "active"|"invited"|None,
                        "specialty": str, "status": str}
    """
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
        row.full_name = f"O-INT {role} {phone[-4:]}"
        db.add(row)
        db.flush()
        return row

    admin = user(SYSTEM_ADMIN, "admin")
    ids = {"clinic": clinic.id, "admin": admin.id}
    for phone, spec in doctors.items():
        doctor_user = user(phone, "doctor")
        db.add(
            Doctor(
                user_id=doctor_user.id,
                is_verified=spec.get("verified", True),
                verified_by_user_id=admin.id if spec.get("verified", True) else None,
                specialty=spec.get("specialty", "unspecified"),
                specialty_status=spec.get("status", "unconfirmed"),
            )
        )
        if spec.get("membership", "active"):
            db.add(
                DoctorClinicMembership(
                    doctor_user_id=doctor_user.id,
                    clinic_id=clinic.id,
                    status=spec.get("membership", "active"),
                )
            )
        ids[phone] = doctor_user.id
    db.commit()
    db.close()
    return ids


def login(phone: str, *, raise_server_exceptions: bool = True):
    client = TestClient(app, raise_server_exceptions=raise_server_exceptions)
    response = client.post(
        "/api/auth/login", json={"phone": phone, "password": PWD}, headers={"X-Clinic-Slug": SLUG}
    )
    assert response.status_code == 200, (phone, response.text[:200])
    client.cookies.clear()
    return client, {
        "Authorization": f"Bearer {_session_access_token(response)}",
        "X-Clinic-Slug": SLUG,
    }


def doctor_row(user_id: int):
    from app.models.doctor import Doctor

    db = SessionLocal()
    try:
        row = db.query(Doctor).filter(Doctor.user_id == user_id).one()
        db.expunge(row)
        return row
    finally:
        db.close()


def audits(user_id: int) -> list:
    from app.models.doctor import Doctor, DoctorSpecialtyAudit

    db = SessionLocal()
    try:
        doctor = db.query(Doctor).filter(Doctor.user_id == user_id).one()
        rows = (
            db.query(DoctorSpecialtyAudit)
            .filter(DoctorSpecialtyAudit.doctor_id == doctor.id)
            .order_by(DoctorSpecialtyAudit.id)
            .all()
        )
        for row in rows:
            db.expunge(row)
        return rows
    finally:
        db.close()


def set_membership(user_id: int, status: str) -> None:
    from app.models.doctor_clinic_membership import DoctorClinicMembership

    db = SessionLocal()
    db.query(DoctorClinicMembership).filter(
        DoctorClinicMembership.doctor_user_id == user_id
    ).update({"status": status})
    db.commit()
    db.close()


def declare_as(user_id: int, specialty: str, subspecialties=None, *, session=None) -> dict:
    """PUT /eb-feed/profession through the endpoint function, in its own session."""
    from app.api.endpoints import eb_feed
    from app.models.user import User

    db = session or SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).one()
        return eb_feed.declare_profession(
            data=eb_feed.DoctorProfessionIn(specialty=specialty, subspecialties=subspecialties),
            current_user=user,
            db=db,
        )
    finally:
        if session is None:
            db.close()


def barrier_after_reads(session, barrier: threading.Barrier) -> None:
    """Make `session` wait at its first flush — after its reads, before its writes.

    Two writers that do not serialize both reach the barrier with the same stale view.
    A writer that holds a row lock keeps the other one from reaching it: the barrier then
    times out, which is the evidence the lock serialized them.
    """
    state = {"done": False}

    @event.listens_for(session, "before_flush")
    def _wait(sess, flush_context, instances):
        if state["done"] or not (sess.new or sess.dirty):
            return
        state["done"] = True
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass
