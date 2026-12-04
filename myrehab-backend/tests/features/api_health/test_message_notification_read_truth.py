"""A message notification names its patient, and stops being "unread" once the
conversation was read (NOTIF-001 / NOTIF-003).

Filed as backend-o1-doctor-message-notification-truth.md. Two defects, one class:

1. `POST /api/messages/my/send` emitted `doctor_message` with no `patient_id`,
   so the doctor's Today row, inbox row and every client had no patient
   identity for a message and could not open the right conversation.
2. Reading a conversation stamped `Message.read_at` but never touched the
   `Notification` rows that reference those messages. The badge and the
   conversation then held two different definitions of "unread": the doctor
   read the thread and Today still listed it as waiting work.

The contract proven here: read is READ, not resolution. The notification is
marked read (`read_at`, `status="read"`) and is deliberately NOT resolved and
NOT acknowledged — acknowledging is a clinical act the doctor performs, and
opening a chat is not that act.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="message notification read journey requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "MsgRead123!"
SLUG = "msg_read_truth"
ADMP, DOCP = "+998954100002", "+998954100001"


@pytest.fixture
def world():
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.user import User

    db = SessionLocal()

    def user(phone, role):
        row = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        row.phone = phone
        row.full_name = f"NOTIF {role}"
        db.add(row)
        db.flush()
        return row

    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()
    admin = user(ADMP, "clinic_admin")
    db.add(DoctorClinicMembership(doctor_user_id=admin.id, clinic_id=clinic.id, status="active"))
    doctor = user(DOCP, "doctor")
    db.add(
        Doctor(
            user_id=doctor.id,
            is_verified=True,
            specialty="rehabilitation",
            specialty_status="verified",
        )
    )
    db.add(DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic.id, status="active"))
    db.commit()
    ids = {"clinic_id": clinic.id, "doctor_id": doctor.id}
    db.close()
    return ids


def _login(phone):
    client = TestClient(app)
    response = client.post(
        "/api/auth/login", json={"phone": phone, "password": PWD}, headers={"X-Clinic-Slug": SLUG}
    )
    assert response.status_code == 200, f"login {phone}: {response.text[:200]}"
    client.cookies.clear()
    return {"Authorization": f"Bearer {_session_access_token(response)}", "X-Clinic-Slug": SLUG}


def _onboard_patient(client, admin_headers, doctor_id, phone):
    response = client.post(
        "/api/clinic/patients",
        headers=admin_headers,
        json={
            "full_name": "Notif Patient",
            "phone": phone,
            "diagnosis": "low back pain",
            "doctor_id": doctor_id,
        },
    )
    assert response.status_code in (200, 201), f"onboard: {response.text[:200]}"
    patient_id = response.json().get("patient_id") or response.json().get("id")
    assert patient_id

    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    patient_user = db.query(User).filter(User.id == patient.user_id).first()
    patient_user.hashed_password = get_password_hash(PWD)
    patient_user.is_active = True
    db.commit()
    patient_phone = patient_user.phone
    db.close()
    return patient_id, patient_phone


def _message_notifications(user_id: int):
    from app.models.notification import Notification

    db = SessionLocal()
    try:
        rows = (
            db.query(Notification)
            .filter(
                Notification.user_id == user_id,
                Notification.reference_type == "message",
            )
            .order_by(Notification.id)
            .all()
        )
        for row in rows:
            db.expunge(row)
        return rows
    finally:
        db.close()


def test_doctor_message_notification_names_its_patient_and_clears_when_read(world):
    client = TestClient(app)
    admin_headers = _login(ADMP)
    doctor_headers = _login(DOCP)
    patient_id, patient_phone = _onboard_patient(
        client, admin_headers, world["doctor_id"], "+998954100003"
    )
    patient_headers = _login(patient_phone)

    # The patient writes to their doctor.
    response = client.post(
        "/api/messages/my/send", headers=patient_headers, json={"content": "My knee hurts today"}
    )
    assert response.status_code == 200, response.text[:200]
    message_id = response.json()["id"]

    # Today lists exactly that one message, and it names the patient it is
    # about. Without patient_id the doctor's work queue cannot open the
    # conversation the row refers to.
    today = client.get("/api/doctor/today", headers=doctor_headers)
    assert today.status_code == 200, today.text[:200]
    body = today.json()
    assert body["counts"]["messages"] == 1, body["counts"]
    item = body["blocks"]["messages"][0]
    assert item["patient_id"] == patient_id, f"message notification has no patient: {item}"
    assert item["deep_link"] == f"/messages/{message_id}", item

    # The doctor opens the conversation. This GET marks the patient's messages
    # read (messages.py get_patient_conversation).
    conversation = client.get(f"/api/messages/patient/{patient_id}", headers=doctor_headers)
    assert conversation.status_code == 200, conversation.text[:200]
    assert any(m["id"] == message_id for m in conversation.json())

    # The badge must now agree with the conversation.
    today = client.get("/api/doctor/today", headers=doctor_headers)
    assert today.status_code == 200
    body = today.json()
    assert body["counts"]["messages"] == 0, (
        "the doctor read the conversation and Today still counts it as waiting work: "
        f"{body['blocks']['messages']}"
    )

    # Read is not resolution: the row is read, never silently resolved or
    # acknowledged on the doctor's behalf.
    rows = _message_notifications(world["doctor_id"])
    assert len(rows) == 1, rows
    notification = rows[0]
    assert notification.reference_id == message_id
    assert notification.patient_id == patient_id
    assert notification.read_at is not None
    assert notification.status == "read"
    assert notification.is_resolved is False, "reading a chat must not resolve the notification"
    assert notification.acknowledged_at is None, (
        "reading a chat must not acknowledge the notification on the doctor's behalf"
    )


def test_patient_message_notification_clears_when_the_patient_reads_the_thread(world):
    """The same class on the patient side: the bell and the chat must agree."""
    client = TestClient(app)
    admin_headers = _login(ADMP)
    doctor_headers = _login(DOCP)
    patient_id, patient_phone = _onboard_patient(
        client, admin_headers, world["doctor_id"], "+998954100004"
    )
    patient_headers = _login(patient_phone)

    response = client.post(
        f"/api/messages/send?patient_id={patient_id}",
        headers=doctor_headers,
        json={"content": "Please keep the brace on for two more days"},
    )
    assert response.status_code == 200, response.text[:200]
    message_id = response.json()["id"]

    badge = client.get("/api/patient/notifications/unread-count", headers=patient_headers)
    assert badge.status_code == 200, badge.text[:200]
    assert badge.json()["unread_count"] == 1, badge.json()

    from app.models.patient import Patient

    db = SessionLocal()
    patient_user_id = db.query(Patient).filter(Patient.id == patient_id).first().user_id
    db.close()

    rows = _message_notifications(patient_user_id)
    assert len(rows) == 1 and rows[0].reference_id == message_id, rows
    assert rows[0].patient_id == patient_id, f"patient message notification has no patient: {rows}"

    # The patient opens the thread; the doctor's messages are marked read.
    thread = client.get("/api/messages/my", headers=patient_headers)
    assert thread.status_code == 200, thread.text[:200]
    assert any(m["id"] == message_id for m in thread.json())

    badge = client.get("/api/patient/notifications/unread-count", headers=patient_headers)
    assert badge.status_code == 200
    assert badge.json()["unread_count"] == 0, (
        "the patient read the message and the bell still counts it unread"
    )

    rows = _message_notifications(patient_user_id)
    assert rows[0].read_at is not None and rows[0].status == "read"
    assert rows[0].is_resolved is False
    assert rows[0].acknowledged_at is None


def _stamp_message_read_without_the_cascade(message_id: int) -> None:
    """Recreate the state the pre-NOTIF-001 code left behind.

    Every conversation GET before that fix stamped `messages.read_at` and left
    the notification alone, so a live database holds messages that are read
    with notifications that are not. This is that row, written the same way.
    """
    from sqlalchemy import text

    db = SessionLocal()
    db.execute(text("UPDATE messages SET read_at = now() WHERE id = :mid"), {"mid": message_id})
    db.commit()
    db.close()


def test_rereading_a_conversation_repairs_an_old_unread_notification(world):
    """B5. The cascade synchronized only the ids it had just flipped, so a
    message already stamped read kept its unread notification for ever: no
    later read could ever repair it, and no migration did either. Reading the
    conversation is the moment the truth is known, so it is the moment the
    mismatch is fixed."""
    client = TestClient(app)
    admin_headers = _login(ADMP)
    doctor_headers = _login(DOCP)
    patient_id, patient_phone = _onboard_patient(
        client, admin_headers, world["doctor_id"], "+998954100005"
    )
    patient_headers = _login(patient_phone)

    response = client.post(
        "/api/messages/my/send", headers=patient_headers, json={"content": "Old unread message"}
    )
    assert response.status_code == 200, response.text[:200]
    message_id = response.json()["id"]

    _stamp_message_read_without_the_cascade(message_id)

    rows = _message_notifications(world["doctor_id"])
    assert len(rows) == 1 and rows[0].read_at is None, (
        "precondition: the message is read and its notification is not"
    )
    today = client.get("/api/doctor/today", headers=doctor_headers)
    assert today.json()["counts"]["messages"] == 1, "precondition: Today still counts it"

    # The doctor opens the conversation again. Nothing flips to read this time —
    # the message already was.
    conversation = client.get(f"/api/messages/patient/{patient_id}", headers=doctor_headers)
    assert conversation.status_code == 200, conversation.text[:200]

    rows = _message_notifications(world["doctor_id"])
    assert rows[0].read_at is not None and rows[0].status == "read", (
        "rereading the conversation did not repair the stale unread notification"
    )
    assert rows[0].is_resolved is False and rows[0].acknowledged_at is None

    today = client.get("/api/doctor/today", headers=doctor_headers)
    assert today.json()["counts"]["messages"] == 0, today.json()["blocks"]["messages"]


def test_a_failed_cascade_leaves_the_messages_unread_rather_than_half_written(world, monkeypatch):
    """B5b. The message write committed, then the cascade committed separately
    and swallowed its own failure. A successful 200 could therefore leave
    exactly half the transition on disk, permanently — the next read saw the
    message as already-read and never retried. Both writes now land in one
    transaction, so a failure leaves nothing and the retry does the whole job."""
    import app.api.endpoints.messages as messages_module

    client = TestClient(app)
    admin_headers = _login(ADMP)
    doctor_headers = _login(DOCP)
    patient_id, patient_phone = _onboard_patient(
        client, admin_headers, world["doctor_id"], "+998954100006"
    )
    patient_headers = _login(patient_phone)

    response = client.post(
        "/api/messages/my/send", headers=patient_headers, json={"content": "Atomic or nothing"}
    )
    assert response.status_code == 200, response.text[:200]
    message_id = response.json()["id"]

    def _boom(*args, **kwargs):
        raise RuntimeError("notification store unavailable")

    monkeypatch.setattr(messages_module, "mark_message_notifications_read", _boom)

    failing = TestClient(app, raise_server_exceptions=False)
    conversation = failing.get(f"/api/messages/patient/{patient_id}", headers=doctor_headers)
    assert conversation.status_code == 500, (
        f"the endpoint swallowed a failed cascade and answered {conversation.status_code}"
    )

    from app.models.message import Message

    db = SessionLocal()
    message = db.query(Message).filter(Message.id == message_id).one()
    still_unread = message.read_at is None
    db.close()
    assert still_unread, (
        "the message was committed as read while its notification was not — "
        "exactly the half-written state that no later read can repair"
    )

    # With the failure removed, one retry completes both halves.
    monkeypatch.undo()
    conversation = client.get(f"/api/messages/patient/{patient_id}", headers=doctor_headers)
    assert conversation.status_code == 200, conversation.text[:200]
    rows = _message_notifications(world["doctor_id"])
    assert rows[0].read_at is not None and rows[0].status == "read"
