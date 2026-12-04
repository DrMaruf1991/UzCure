"""Seeing a nurse visit is not permission to perform it.

Reproduced 2026-09-17 on the local tenant (request backend-o3-nurse-visit-write-authorization,
evidence D:/UzCureWork/evidence/opus-3/flows/flow007-authz.json): a caregiver started a visit and
recorded a heart rate that entered the canonical PatientVitalSign stream, the patient cancelled
the nurse's visit and wrote its outcome, and a doctor completed a visit assigned to the nurse.

Root: every mutating handler in app/api/endpoints/nurse_visits.py authorised through
`_get_authorized_visit`, i.e. the READ scope `_visit_access_filter`, which rightly lets the
patient, the treating doctor, a linked caregiver, the clinic admin and the platform admin see
the visit. Read visibility was write permission.

Contract proven here, through the real app on Postgres:
- performing the visit (start, complete, vitals, location, PATCH) belongs to the nurse the
  visit is assigned to; every other role that can read the visit gets 403 and nothing changes;
  a nurse the visit is not assigned to cannot see it and gets 404;
- deleting a visit: the assigned nurse or the platform admin (record administration, by id);
- the platform admin cannot READ or perform a visit at all (404): system administration is
  not clinical access (app/api/deps/patient_access.py, 2026-09-29; until then it read the visit);
- creating a visit: clinical/scheduling roles (nurse, gp, doctor, clinic_admin) within their
  patient access; the patient, the caregiver and the platform admin get 403 (the admin
  booked visits until 2026-09-29; scheduling care for a patient is a clinical relationship);
- reading is unchanged: patient, doctor, caregiver still read the visit.

The route matrix is checked against the router itself, so a new write endpoint that is not
classified here fails this test instead of silently inheriting the read scope.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="nurse visit write authority journey requires Postgres",
    ),
]

from datetime import date, datetime, timezone

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "NvWrite123!"
SLUG = "nv_write"
NURSE_NAME = "Nadia Assigned"
PHONES = {
    "nurse": "+998955200001",
    "other_nurse": "+998955200002",
    "doctor": "+998955200003",
    "patient": "+998955200004",
    "caregiver": "+998955200005",
    "clinic_admin": "+998955200006",
    "admin": "+998955200007",
}

# Every non-GET route on the nurse-visit router, with a valid body. Adding a write route
# without classifying it here fails test_every_write_route_is_classified.
VISIT_WRITES = {
    ("POST", "/{visit_id}/start"): None,
    ("POST", "/{visit_id}/complete"): None,
    ("POST", "/{visit_id}/vitals"): {"heart_rate": 71},
    ("POST", "/{visit_id}/location"): {"address": "overwritten"},
    ("PATCH", "/{visit_id}"): {"status": "cancelled", "outcome": "not the nurse"},
    ("DELETE", "/{visit_id}"): None,
}
CREATE = ("POST", "/")


@pytest.fixture
def world():
    from app.models.caregiver import CaregiverLink
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.doctor_patient import DoctorPatient
    from app.models.nurse_visit import NurseVisit
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()

    users = {}
    for key, phone in PHONES.items():
        role = "nurse" if key.endswith("nurse") else key
        user = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        user.phone = phone
        user.full_name = NURSE_NAME if key == "nurse" else f"NV {key}"
        db.add(user)
        db.flush()
        users[key] = user
        if role in ("doctor", "clinic_admin", "nurse"):
            db.add(
                DoctorClinicMembership(doctor_user_id=user.id, clinic_id=clinic.id, status="active")
            )
    db.add(Doctor(user_id=users["doctor"].id, is_verified=True, specialty="neurology"))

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
    db.flush()

    def visit():
        row = NurseVisit(
            patient_id=patient.id,
            patient_name="Pat",
            patient_address="original address",
            visit_type="patronage",
            scheduled_date=date.today(),
            scheduled_time="10:00",
            priority="medium",
            assigned_nurse=NURSE_NAME,
            assigned_nurse_user_id=users["nurse"].id,
            status="scheduled",
        )
        db.add(row)
        db.flush()
        return row.id

    ids = {"patient_id": patient.id, "clinic_id": clinic.id, "new_visit": visit}
    db.commit()
    yield ids, db
    db.close()


def _headers(key):
    client = TestClient(app)
    response = client.post(
        "/api/auth/login",
        json={"phone": PHONES[key], "password": PWD},
        headers={"X-Clinic-Slug": SLUG},
    )
    assert response.status_code == 200, f"login {key}: {response.text[:200]}"
    return {"Authorization": f"Bearer {_session_access_token(response)}", "X-Clinic-Slug": SLUG}


def _call(client, headers, method, path, visit_id, body):
    url = "/api/nurse-visits" + path.replace("{visit_id}", str(visit_id))
    return client.request(method, url, headers=headers, json=body)


def _snapshot(visit_id):
    from app.models.nurse_visit import NurseVisit
    from app.models.patient_vital_sign import PatientVitalSign

    db = SessionLocal()
    try:
        row = db.get(NurseVisit, visit_id)
        state = (
            None
            if row is None
            else (row.status, row.outcome, row.patient_address, row.vitals, row.started_at)
        )
        return state, db.query(PatientVitalSign).count()
    finally:
        db.close()


def test_every_write_route_is_classified():
    from app.api.endpoints.nurse_visits import router

    writes = {
        (method, route.path)
        for route in router.routes
        for method in route.methods
        if method not in ("GET", "HEAD", "OPTIONS")
    }
    assert writes == set(VISIT_WRITES) | {CREATE}, (
        "a nurse-visit write route is not classified in this test; decide who may perform it"
    )


@pytest.mark.parametrize("route", list(VISIT_WRITES), ids=lambda r: f"{r[0]} {r[1]}")
@pytest.mark.parametrize("actor", ["caregiver", "patient", "doctor", "clinic_admin"])
def test_a_reader_who_is_not_the_assigned_nurse_cannot_perform_the_visit(world, actor, route):
    ids, db = world
    visit_id = ids["new_visit"]()
    db.commit()
    client = TestClient(app)
    headers = _headers(actor)

    # The actor legitimately reads the visit ...
    assert client.get(f"/api/nurse-visits/{visit_id}", headers=headers).status_code == 200

    before = _snapshot(visit_id)
    method, path = route
    response = _call(client, headers, method, path, visit_id, VISIT_WRITES[route])
    # ... and is refused the write, with nothing persisted.
    assert response.status_code == 403, f"{actor} {method} {path}: {response.status_code}"
    assert _snapshot(visit_id) == before


@pytest.mark.parametrize(
    "route",
    [r for r in VISIT_WRITES if r[0] != "DELETE"],
    ids=lambda r: f"{r[0]} {r[1]}",
)
def test_the_platform_admin_neither_reads_nor_documents_the_visit(world, route):
    """Until 2026-09-29 this pinned a 200 on the read and a 403 on the write.
    System administration is not clinical access: the admin cannot find the
    visit (404) and every write is refused the same way, with nothing persisted."""
    ids, db = world
    visit_id = ids["new_visit"]()
    db.commit()
    client = TestClient(app)
    headers = _headers("admin")
    assert client.get(f"/api/nurse-visits/{visit_id}", headers=headers).status_code == 404
    before = _snapshot(visit_id)
    method, path = route
    response = _call(client, headers, method, path, visit_id, VISIT_WRITES[route])
    assert response.status_code == 404, f"admin {method} {path}: {response.status_code}"
    assert _snapshot(visit_id) == before


@pytest.mark.parametrize("route", list(VISIT_WRITES), ids=lambda r: f"{r[0]} {r[1]}")
def test_a_nurse_the_visit_is_not_assigned_to_cannot_find_it(world, route):
    ids, db = world
    visit_id = ids["new_visit"]()
    db.commit()
    client = TestClient(app)
    before = _snapshot(visit_id)
    method, path = route
    response = _call(client, _headers("other_nurse"), method, path, visit_id, VISIT_WRITES[route])
    assert response.status_code == 404
    assert _snapshot(visit_id) == before


def test_the_assigned_nurse_performs_the_whole_visit(world):
    from app.models.patient_vital_sign import PatientVitalSign
    from app.models.user import User

    ids, db = world
    visit_id = ids["new_visit"]()
    db.commit()
    client = TestClient(app)
    headers = _headers("nurse")

    def ok(method, path):
        response = _call(client, headers, method, path, visit_id, VISIT_WRITES[(method, path)])
        assert response.status_code == 200, f"{method} {path}: {response.text[:200]}"
        return response

    ok("POST", "/{visit_id}/start")
    ok("POST", "/{visit_id}/vitals")
    ok("POST", "/{visit_id}/location")
    ok("POST", "/{visit_id}/complete")

    check = SessionLocal()
    nurse_id = check.query(User.id).filter(User.role == "nurse", User.full_name_hash.isnot(None))
    vital = check.query(PatientVitalSign).one()
    assert vital.heart_rate == 71
    assert vital.recorded_by in {row[0] for row in nurse_id}
    check.close()
    assert client.get(f"/api/nurse-visits/{visit_id}", headers=headers).json()["status"] == (
        "completed"
    )

    patched = ids["new_visit"]()
    db.commit()
    response = client.patch(
        f"/api/nurse-visits/{patched}", headers=headers, json={"status": "cancelled"}
    )
    assert response.status_code == 200 and response.json()["status"] == "cancelled"
    assert client.delete(f"/api/nurse-visits/{patched}", headers=headers).status_code == 200


def test_the_platform_admin_may_remove_a_visit(world):
    ids, db = world
    visit_id = ids["new_visit"]()
    db.commit()
    response = TestClient(app).delete(f"/api/nurse-visits/{visit_id}", headers=_headers("admin"))
    assert response.status_code == 200
    assert _snapshot(visit_id)[0] is None


def _visit_body(patient_id):
    return {
        "patient_id": patient_id,
        "patient_name": "Pat",
        "patient_address": "addr",
        "visit_type": "patronage",
        "scheduled_date": date.today().isoformat(),
        "scheduled_time": "11:00",
        "assigned_nurse": NURSE_NAME,
    }


@pytest.mark.parametrize("actor", ["caregiver", "patient"])
def test_the_patient_side_cannot_book_a_nurse_visit_onto_the_schedule(world, actor):
    from app.models.nurse_visit import NurseVisit

    ids, _ = world
    response = TestClient(app).post(
        "/api/nurse-visits/", headers=_headers(actor), json=_visit_body(ids["patient_id"])
    )
    assert response.status_code == 403, response.text[:200]
    check = SessionLocal()
    assert check.query(NurseVisit).count() == 0
    check.close()


@pytest.mark.parametrize("actor", ["doctor", "clinic_admin", "nurse"])
def test_clinical_and_scheduling_roles_still_book_visits(world, actor):
    ids, db = world
    if actor == "nurse":
        # The nurse's own patient access comes from an existing assigned visit.
        ids["new_visit"]()
        db.commit()
    response = TestClient(app).post(
        "/api/nurse-visits/", headers=_headers(actor), json=_visit_body(ids["patient_id"])
    )
    assert response.status_code == 200, f"{actor}: {response.text[:200]}"


def test_the_platform_admin_cannot_book_a_nurse_visit(world):
    """Booked until 2026-09-29 (it was in the list above). A visit is care
    scheduled for a patient the caller holds; the platform admin holds none:
    system administration is not clinical access (app/api/deps/patient_access.py)."""
    from app.models.nurse_visit import NurseVisit

    ids, _ = world
    response = TestClient(app).post(
        "/api/nurse-visits/", headers=_headers("admin"), json=_visit_body(ids["patient_id"])
    )
    assert response.status_code == 403, response.text[:200]
    check = SessionLocal()
    assert check.query(NurseVisit).count() == 0
    check.close()


@pytest.mark.parametrize("actor", ["caregiver", "patient", "doctor", "nurse"])
def test_reading_is_unchanged(world, actor):
    ids, db = world
    visit_id = ids["new_visit"]()
    db.commit()
    headers = _headers(actor)
    client = TestClient(app)
    assert client.get(f"/api/nurse-visits/{visit_id}", headers=headers).status_code == 200
    assert any(
        v["id"] == visit_id for v in client.get("/api/nurse-visits/", headers=headers).json()
    )
