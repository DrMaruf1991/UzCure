"""Every notification row carries its surface category, actionability and deep link.

Defect (coord/requests/backend-o1-patient-notification-no-deeplink.md): the sync
router (notify -> route_sync, prepare_push=False) staged the patient's row in
notification_router._stage_event, and category / actionability / deep_link were
assigned only inside _prepare_push. A doctor's message reached the patient's
notification centre with deep_link NULL and category NULL, so it could not open the
message or be filed under "Messages". Direct writers (mdt_coordination, alert_compat)
never set them either.

Contract: the three fields are stamped when the row is created, on every creation path
(model-level, app/models/notification.py), from app/services/notification_surfaces.py.
Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="notification link journey requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "NotifLink123!"
SLUG = "notif_link"
DOCTOR, PATIENT = "+998955700001", "+998955700002"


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

    def user(phone, role):
        row = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        row.phone = phone
        row.full_name = f"O-INT {role}"
        db.add(row)
        db.flush()
        return row

    doctor = user(DOCTOR, "doctor")
    db.add(
        Doctor(
            user_id=doctor.id,
            is_verified=True,
            specialty="rehabilitation",
            specialty_status="verified",
        )
    )
    db.add(DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic.id, status="active"))
    patient_user = user(PATIENT, "patient")
    patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active")
    db.add(patient)
    db.flush()
    db.add(
        DoctorPatient(
            clinic_id=clinic.id, patient_id=patient.id, doctor_id=doctor.id, status="active"
        )
    )
    db.commit()
    ids = {"patient": patient.id, "patient_user": patient_user.id, "doctor": doctor.id}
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


def test_a_doctor_message_opens_that_message_for_the_patient(world):
    doctor, doctor_headers = _session(DOCTOR)
    sent = doctor.post(
        f"/api/messages/send?patient_id={world['patient']}",
        json={"content": "Please keep the brace on tonight."},
        headers=doctor_headers,
    )
    assert sent.status_code == 200, sent.text[:200]
    message_id = sent.json()["id"]

    patient, patient_headers = _session(PATIENT)
    listed = patient.get("/api/patient/notifications?filter_type=all", headers=patient_headers)

    assert listed.status_code == 200, listed.text[:200]
    body = listed.json()
    items = body.get("notifications", body) if isinstance(body, dict) else body
    (row,) = [n for n in items if n.get("type") == "doctor_message_to_patient"]
    assert row["deep_link"] == f"/messages/{message_id}", row
    assert row["category"] == "messages", row


def test_every_routed_event_type_is_stamped_on_the_sync_path(world):
    """Guard for the class: every routing rule, through notify(), with a reference."""
    from app.models.notification import Notification
    from app.services.notification_router import ROUTING_RULES, notify
    from app.services.notification_surfaces import (
        actionability_for_event,
        build_deep_link,
        surface_for_event,
    )

    db = SessionLocal()
    try:
        missing = []
        written = 0
        for index, event_type in enumerate(sorted(ROUTING_RULES)):
            reference_id = 9000 + index
            notify(
                db,
                event_type,
                patient_id=world["patient"],
                doctor_user_id=world["doctor"],
                title="t",
                body="b",
                reference_type="message",
                reference_id=reference_id,
            )
            rows = (
                db.query(Notification)
                .filter(
                    Notification.notification_type == event_type,
                    Notification.reference_id == reference_id,
                )
                .all()
            )
            written += len(rows)
            for row in rows:
                expected = (
                    surface_for_event(event_type),
                    actionability_for_event(event_type),
                    build_deep_link("message", reference_id, world["patient"]),
                )
                if (row.category, row.actionability, row.deep_link) != expected:
                    missing.append((event_type, row.category, row.actionability, row.deep_link))
    finally:
        db.close()

    assert written > 0
    assert missing == [], missing


def test_a_direct_writer_gets_the_same_fields(world):
    """mdt_coordination and alert_compat construct Notification rows themselves."""
    from app.models.notification import Notification
    from app.services import alert_compat

    db = SessionLocal()
    try:
        direct = Notification(
            user_id=world["doctor"],
            title="MDT invitation",
            body="",
            notification_type="mdt_case_session",
            priority="normal",
            reference_type="mdt_case_session",
            reference_id=41,
            status="pending",
        )
        db.add(direct)
        db.commit()
        alert = alert_compat.create_alert(
            db,
            patient_id=world["patient"],
            type="patient_alert",
            message="SpO2 88%",
            severity="high",
            target_user_id=world["doctor"],
        )
        db.refresh(direct)
        db.refresh(alert)
        observed = {
            "mdt": (direct.category, direct.actionability, direct.deep_link),
            "alert": (alert.category, alert.actionability, alert.deep_link),
        }
    finally:
        db.close()

    assert observed == {
        "mdt": ("mdt", "action_required", "/mdt/sessions/41"),
        "alert": ("critical", "action_required", f"/patients/{world['patient']}"),
    }
