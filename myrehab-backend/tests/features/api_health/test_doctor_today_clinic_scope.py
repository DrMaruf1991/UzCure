"""Doctor Today shows one clinic's work, never another clinic's patients.

Round 2 of NOTIF-001, from the external GPT-6-astra review of `38413f4c`.

`build_doctor_today` is handed `clinic_id` and the doctor's authorized
`patient_ids`, and used NEITHER to scope its notification query: rows were
selected by recipient, time window, surface, `is_resolved` and `read_at` alone.
For a doctor who works in two clinics, clinic A's Today page listed clinic B's
notifications.

That was latent before `38413f4c` because doctor message rows carried
`patient_id=NULL`. Naming the patient on those rows — the fix for NOTIF-003 —
turned a contentless row into a cross-tenant disclosure: the patient id, the
message body (carried as `reason`) and a deep link into the other clinic's
conversation. Only `patient_name` was ever scoped, because the endpoint
attaches it from the authorized map; everything else came straight off the row.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="doctor today clinic scope journey requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "TodayScope123!"
SLUG_A, SLUG_B = "today_scope_a", "today_scope_b"
DOCP = "+998954400001"
PAT_A, PAT_B = "+998954400002", "+998954400003"


@pytest.fixture
def world():
    """One doctor, two clinics, one patient assigned to them in each."""
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.doctor_patient import DoctorPatient
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()

    def user(phone, role, name):
        row = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        row.phone = phone
        row.full_name = name
        db.add(row)
        db.flush()
        return row

    clinic_a = Clinic(slug=SLUG_A, name=SLUG_A)
    clinic_b = Clinic(slug=SLUG_B, name=SLUG_B)
    db.add_all([clinic_a, clinic_b])
    db.flush()

    doctor = user(DOCP, "doctor", "Two Clinic Doctor")
    db.add(
        Doctor(
            user_id=doctor.id,
            is_verified=True,
            specialty="rehabilitation",
            specialty_status="verified",
        )
    )
    for clinic in (clinic_a, clinic_b):
        db.add(
            DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic.id, status="active")
        )

    ids = {"clinic_a": clinic_a.id, "clinic_b": clinic_b.id, "doctor": doctor.id}
    for key, phone, clinic in (("a", PAT_A, clinic_a), ("b", PAT_B, clinic_b)):
        patient_user = user(phone, "patient", f"Patient {key.upper()}")
        patient = Patient(
            user_id=patient_user.id,
            clinic_id=clinic.id,
            diagnosis="low back pain",
            enrollment_status="active",
        )
        db.add(patient)
        db.flush()
        db.add(
            DoctorPatient(
                doctor_id=doctor.id,
                patient_id=patient.id,
                clinic_id=clinic.id,
                status="active",
            )
        )
        ids[f"patient_{key}"] = patient.id
    db.commit()
    db.close()
    return ids


def _login(phone, slug):
    client = TestClient(app)
    response = client.post(
        "/api/auth/login", json={"phone": phone, "password": PWD}, headers={"X-Clinic-Slug": slug}
    )
    assert response.status_code == 200, f"login {phone}@{slug}: {response.text[:200]}"
    client.cookies.clear()
    return {"Authorization": f"Bearer {_session_access_token(response)}", "X-Clinic-Slug": slug}


SECRET = "My knee is swollen and I cannot bear weight"


def test_today_in_one_clinic_never_shows_another_clinics_message(world):
    client = TestClient(app)

    # The clinic-B patient writes to the doctor. This creates the doctor's
    # `doctor_message` notification, now carrying patient B's id.
    sent = client.post(
        "/api/messages/my/send",
        headers=_login(PAT_B, SLUG_B),
        json={"content": SECRET},
    )
    assert sent.status_code == 200, sent.text[:200]

    # The doctor opens Today while working in clinic A.
    today = client.get("/api/doctor/today", headers=_login(DOCP, SLUG_A))
    assert today.status_code == 200, today.text[:200]
    body = today.json()

    messages = body["blocks"]["messages"]
    assert body["counts"]["messages"] == 0, (
        f"clinic A's Today counted a clinic B message: {messages}"
    )
    assert messages == [], messages

    leaked = [
        item
        for block in body["blocks"].values()
        for item in (block["items"] if isinstance(block, dict) else block)
        if item.get("patient_id") == world["patient_b"]
    ]
    assert not leaked, f"a clinic B patient appeared on clinic A's Today page: {leaked}"
    assert SECRET not in today.text, "a clinic B message body was served to clinic A"


def test_the_doctor_still_sees_that_message_in_its_own_clinic(world):
    """The scope must bound the page, not empty it."""
    client = TestClient(app)
    sent = client.post(
        "/api/messages/my/send",
        headers=_login(PAT_B, SLUG_B),
        json={"content": SECRET},
    )
    assert sent.status_code == 200, sent.text[:200]
    message_id = sent.json()["id"]

    today = client.get("/api/doctor/today", headers=_login(DOCP, SLUG_B))
    assert today.status_code == 200, today.text[:200]
    body = today.json()
    assert body["counts"]["messages"] == 1, body["counts"]
    item = body["blocks"]["messages"][0]
    assert item["patient_id"] == world["patient_b"]
    assert item["deep_link"] == f"/messages/{message_id}"


def test_a_legacy_row_with_no_patient_id_is_scoped_through_its_message(world):
    """Rows written before NOTIF-003 carry `patient_id=NULL`. They must not
    become the way a cross-clinic row survives the new filter — the scope is
    derived through the message the row references."""
    from app.models.notification import Notification

    client = TestClient(app)
    sent = client.post(
        "/api/messages/my/send",
        headers=_login(PAT_B, SLUG_B),
        json={"content": SECRET},
    )
    assert sent.status_code == 200, sent.text[:200]

    # Rewrite the row into the pre-NOTIF-003 shape.
    db = SessionLocal()
    row = (
        db.query(Notification)
        .filter(
            Notification.user_id == world["doctor"],
            Notification.reference_type == "message",
        )
        .one()
    )
    row.patient_id = None
    db.commit()
    db.close()

    today = client.get("/api/doctor/today", headers=_login(DOCP, SLUG_A))
    assert today.status_code == 200, today.text[:200]
    body = today.json()
    assert body["counts"]["messages"] == 0, (
        f"a legacy NULL-patient row from clinic B survived clinic A's scope: "
        f"{body['blocks']['messages']}"
    )
    assert SECRET not in today.text

    today_b = client.get("/api/doctor/today", headers=_login(DOCP, SLUG_B))
    assert today_b.json()["counts"]["messages"] == 1, (
        "the legacy row must still reach the doctor in its OWN clinic"
    )
