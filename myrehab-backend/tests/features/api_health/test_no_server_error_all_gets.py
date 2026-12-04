"""Whole-API no-5xx gate for GET endpoints.

The PHI/SaMD smoke gate (tests/features/samd) only covers 9 routers. A live
sweep of EVERY GET route in the OpenAPI surfaced 19 endpoints across 8 more
routers that returned 500 on every call — the same "handler output violates
response_model" class (plus two handlers querying a non-existent DailyLog.plan_id
column). Those were fixed at the root; this gate freezes the whole class:

  drive every GET route (with each role) and assert NONE returns a server error
  (>=500). 503 is allowed (FHIR and a few services are intentionally
  feature-gated off). 401/403/404/422 are expected for role/data/param reasons
  and are not failures — only 5xx is.

Requires Postgres; skips on SQLite.
"""
from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="whole-API GET gate requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "AllGetsGate123!"
DOC, ADM, PAT = "+998946000001", "+998946000002", "+998946000003"
SLUG = "allgets_gate"


@pytest.fixture
def world():
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.doctor_patient import DoctorPatient
    from app.models.rehab_plan import RehabPlan

    db = SessionLocal()

    def user(phone, name, role):
        u = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        u.phone = phone
        u.full_name = name
        db.add(u)
        db.flush()
        return u

    c = Clinic(slug=SLUG, name=SLUG)
    db.add(c)
    db.flush()
    doc = user(DOC, "Doc", "doctor")
    db.add(Doctor(user_id=doc.id, is_verified=True))
    db.add(DoctorClinicMembership(doctor_user_id=doc.id, clinic_id=c.id, status="active"))
    user(ADM, "Adm", "admin")
    pu = user(PAT, "Pat", "patient")
    p = Patient(clinic_id=c.id, user_id=pu.id, enrollment_status="active", diagnosis="low back pain")
    db.add(p)
    db.flush()
    db.add(DoctorPatient(doctor_id=doc.id, patient_id=p.id, clinic_id=c.id, status="active"))
    plan = RehabPlan(patient_id=p.id, clinic_id=c.id, version_number=1, diagnosis="low back pain",
                     status="active")
    db.add(plan)
    db.flush()
    ids = {"patient_id": p.id, "plan_id": plan.id, "clinic_id": c.id, "doctor_id": doc.id}
    db.commit()
    db.close()
    return ids


def _client(phone):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"phone": phone, "password": PWD},
               headers={"X-Clinic-Slug": SLUG})
    assert r.status_code == 200, f"login {phone}: {r.text[:150]}"
    c.cookies.clear()
    return c, {"Authorization": f"Bearer {_session_access_token(r)}", "X-Clinic-Slug": SLUG}


def _fill(path, ids):
    subs = {
        "{patient_id}": str(ids["patient_id"]), "{plan_id}": str(ids["plan_id"]),
        "{clinic_id}": str(ids["clinic_id"]), "{doctor_id}": str(ids["doctor_id"]),
        "{user_id}": str(ids["patient_id"]), "{doctor_user_id}": str(ids["doctor_id"]),
        "{task_id}": "1", "{med_id}": "1", "{vital_id}": "1", "{test_name}": "glucose",
        "{scale_name}": "pain", "{specialty}": "physiotherapy", "{condition_or_phase}": "acute",
        "{category}": "msk", "{condition}": "low_back_pain", "{body_system}": "msk",
        "{exercise_code}": "squat", "{exercise_id}": "ex-001", "{education_id}": "1",
        "{card_id}": "1", "{notification_id}": "1", "{session_id}": "1", "{audit_id}": "1",
        "{goal_id}": "1", "{alert_id}": "1", "{message_id}": "1", "{team_id}": "1",
        "{meeting_id}": "1", "{note_id}": "1", "{assessment_id}": "1", "{log_id}": "1",
        "{id}": "1", "{link_id}": "1", "{consult_id}": "1", "{reminder_id}": "1",
        "{visit_id}": "1", "{event_id}": "1", "{phase_id}": "1", "{snapshot_id}": "1",
        "{badge_id}": "1", "{token}": "x", "{code}": "x", "{slug}": SLUG, "{version}": "1",
        "{pmid}": "1", "{flag_name}": "x", "{cert_id}": "1", "{name}": "x", "{key}": "x",
        "{transaction_id}": "1", "{report_id}": "1", "{template_id}": "1",
    }
    for k, v in subs.items():
        path = path.replace(k, v)
    return path


def _target_gets():
    for path, ops in app.openapi()["paths"].items():
        if "get" in ops:
            yield path


def test_no_server_error_on_any_get_endpoint(world):
    clients = {r: _client(p) for r, p in
               (("patient", PAT), ("doctor", DOC), ("admin", ADM))}
    failures = []
    for path in _target_gets():
        url = _fill(path, world)
        for role, (c, h) in clients.items():
            sc = c.get(url, headers=h).status_code
            if sc >= 500 and sc != 503:  # 503 = intentionally feature-gated
                failures.append(f"{sc} [{role}] {path}")
    assert not failures, (
        "GET endpoints returned a server error (response_model / handler mismatch "
        "class). Fix each at the root:\n  " + "\n  ".join(sorted(set(failures)))
    )
