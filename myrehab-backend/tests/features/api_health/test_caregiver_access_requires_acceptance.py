"""A caregiver invitation the patient sees as "pending" grants nothing.

Reproduced 2026-09-17 on the local stack (request backend-o1-caregiver-pending-but-authorized):
GET /api/patient/family-access showed the seeded caregiver as "pending" (accepted_at null) while
that caregiver read GET /api/caregivers/my-patients and /api/caregivers/patient/1/progress.

Root: two server rules disagreed. The patient-facing status is derived from acceptance
(patient_family._member), and so are the Care team / About & safety screens ("an invite that was
never accepted grants nothing yet"), but every caregiver authorization site filtered only
CaregiverLink.is_active (+ caregiver_user_id). A link bound to a user without acceptance
therefore authorized reads.

Contract (option A of the request, the one the codebase already states): access requires an
accepted link. Proven through the real app on Postgres for every caregiver authorization site:
caregivers router (my-patients, dashboard, progress, tasks/today, observations), the caregiver
app scope (/caregiver/patients, /caregiver/patients/{id}), the shared patient guard
(assert_patient_access, via /api/care-transitions/patient/{id}), nurse-visit read scope and
clinical alerts. The same link becomes usable the moment it is accepted.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="caregiver acceptance journey requires Postgres",
    ),
]

from datetime import date, datetime, timezone

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "CgPending123!"
SLUG = "cg_pending"
PHONES = {"patient": "+998955500001", "caregiver": "+998955500002"}


@pytest.fixture
def world():
    from app.models.caregiver import CaregiverAlert, CaregiverLink
    from app.models.clinic import Clinic
    from app.models.nurse_visit import NurseVisit
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()
    users = {}
    for role, phone in PHONES.items():
        user = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        user.phone = phone
        user.full_name = f"CP {role}"
        db.add(user)
        db.flush()
        users[role] = user
    patient = Patient(
        clinic_id=clinic.id, user_id=users["patient"].id, enrollment_status="active", diagnosis="x"
    )
    db.add(patient)
    db.flush()
    # The seeder's shape: bound to the caregiver's account, active, never accepted.
    link = CaregiverLink(
        patient_id=patient.id,
        caregiver_user_id=users["caregiver"].id,
        caregiver_name="Test Caregiver",
        relation_type="family",
        is_active=True,
        accepted_at=None,
        can_view_progress=True,
        can_view_exercises=True,
        can_view_observations=True,
        can_receive_alerts=True,
        can_log_exercises=True,
    )
    db.add(link)
    db.flush()
    db.add(
        CaregiverAlert(
            caregiver_link_id=link.id,
            patient_id=patient.id,
            alert_type="pain_spike",
            severity="warning",
            title="Pain spike",
            message="clinical",
        )
    )
    visit = NurseVisit(
        patient_id=patient.id,
        patient_name="Pat",
        patient_address="addr",
        visit_type="patronage",
        scheduled_date=date.today(),
        scheduled_time="10:00",
        priority="medium",
        assigned_nurse="Nurse",
        status="scheduled",
    )
    db.add(visit)
    db.commit()
    ids = {"patient_id": patient.id, "link_id": link.id, "visit_id": visit.id}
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


def _caregiver_view(client, headers, pid, visit_id):
    def ids(rows, key="patient_id"):
        return {row[key] for row in rows}

    scope = client.get("/api/caregiver/patients", headers=headers)
    alerts = client.get("/api/caregivers/my/alerts", headers=headers)
    return {
        "my_patients": pid
        in ids(client.get("/api/caregivers/my-patients", headers=headers).json()),
        "dashboard": pid
        in ids(
            client.get("/api/caregivers/dashboard", headers=headers).json().get("patients") or []
        ),
        "progress": client.get(
            f"/api/caregivers/patient/{pid}/progress", headers=headers
        ).status_code,
        "tasks_today": client.get("/api/caregivers/tasks/today", headers=headers).status_code,
        "scope_list": scope.status_code == 200 and pid in ids(scope.json()["patients"]),
        "scope_detail": client.get(f"/api/caregiver/patients/{pid}", headers=headers).status_code,
        "observations_read": client.get(
            f"/api/caregivers/patient/{pid}/observations", headers=headers
        ).status_code,
        "observation_write": client.post(
            f"/api/caregivers/patient/{pid}/observations",
            headers=headers,
            json={"observation_date": date.today().isoformat(), "observation_text": "x"},
        ).status_code,
        "patient_guard": client.get(
            f"/api/care-transitions/patient/{pid}", headers=headers
        ).status_code,
        "nurse_visit": client.get(f"/api/nurse-visits/{visit_id}", headers=headers).status_code,
        "clinical_alert": alerts.status_code == 200
        and any(a.get("alert_type") == "pain_spike" for a in alerts.json().get("alerts", [])),
    }


def test_a_pending_invitation_grants_nothing_and_acceptance_grants_it(world):
    from app.models.caregiver import CaregiverLink

    client = TestClient(app)
    pid = world["patient_id"]
    caregiver = _headers("caregiver")

    family = client.get("/api/patient/family-access", headers=_headers("patient")).json()
    assert [m["status"] for m in family["members"]] == ["pending"]

    assert _caregiver_view(client, caregiver, pid, world["visit_id"]) == {
        "my_patients": False,
        "dashboard": False,
        "progress": 403,
        "tasks_today": 200,
        "scope_list": False,
        "scope_detail": 403,
        "observations_read": 403,
        "observation_write": 403,
        "patient_guard": 403,
        "nurse_visit": 404,
        "clinical_alert": False,
    }
    assert client.get("/api/caregivers/tasks/today", headers=caregiver).json() == []

    db = SessionLocal()
    db.get(CaregiverLink, world["link_id"]).accepted_at = datetime.now(timezone.utc)
    db.commit()
    db.close()

    family = client.get("/api/patient/family-access", headers=_headers("patient")).json()
    assert [m["status"] for m in family["members"]] == ["active"]
    assert _caregiver_view(client, caregiver, pid, world["visit_id"]) == {
        "my_patients": True,
        "dashboard": True,
        "progress": 200,
        "tasks_today": 200,
        "scope_list": True,
        "scope_detail": 200,
        "observations_read": 200,
        "observation_write": 201,
        "patient_guard": 200,
        "nurse_visit": 200,
        "clinical_alert": True,
    }
