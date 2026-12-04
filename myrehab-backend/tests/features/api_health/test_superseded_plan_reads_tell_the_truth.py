"""A replaced plan version is served as history, never as the patient's current plan (FLOW-012 / NOTIF-005).

Filed as backend-o1-superseded-plan-served-as-current.md.

The v2 deliver path marks the previous plan `is_current_version=false` but
leaves its `status="delivered"` — which is right, because the plan WAS
delivered and that fact does not stop being true. The patient-facing reads
then filtered on status alone, so an old plan-notification deep link
(`/plans/4`) opened version 1.3 through `GET /plans/my/current?plan_id=4` and
the response said nothing to distinguish it from the live plan: same status,
same shape, no flag. A patient could follow yesterday's notification and be
shown instructions their clinician had already replaced.

Contract A from the request, proven here: the READ tells the truth.
`is_current_version: false` plus `superseded_by_plan_id: <current plan id>`,
so a client can render history as history. The deliver/approve path is not
touched — this is a read contract, and the generation layer stays frozen.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="superseded plan read journey requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "PlanTruth123!"
SLUG = "plan_truth"
ADMP, DOCP, PATP = "+998954200002", "+998954200001", "+998954200003"


@pytest.fixture
def world():
    """One patient with two delivered versions: v1.0 replaced by v1.1."""
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.rehab_plan import RehabPlan
    from app.models.user import User

    db = SessionLocal()

    def user(phone, role):
        row = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        row.phone = phone
        row.full_name = f"FLOW012 {role}"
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
    patient_user = user(PATP, "patient")
    patient = Patient(user_id=patient_user.id, clinic_id=clinic.id, diagnosis="low back pain")
    db.add(patient)
    db.flush()

    def plan(version, current):
        row = RehabPlan(
            patient_id=patient.id,
            clinic_id=clinic.id,
            version_number=version,
            diagnosis="low back pain",
            status="delivered",
            is_approved=True,
            is_current_version=current,
            # Set explicitly: the column is nullable and the read model types
            # it `int`, so a NULL here would fail response validation for a
            # reason that has nothing to do with version truth.
            duration_weeks=8,
            # Both versions passed readiness: without this the superseded
            # plan's `can_start_now` would be false for an unrelated reason
            # and the assertion below would prove nothing.
            readiness_check_completed=True,
            readiness_check_passed=True,
        )
        db.add(row)
        db.flush()
        return row

    old = plan(1.0, False)
    current = plan(1.1, True)
    db.commit()
    ids = {"old_plan_id": old.id, "current_plan_id": current.id, "patient_id": patient.id}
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


def test_my_current_with_a_plan_id_says_when_the_version_was_replaced(world):
    client = TestClient(app)
    headers = _login(PATP)

    # The bare read still resolves to the live plan.
    response = client.get("/api/plans/my/current", headers=headers)
    assert response.status_code == 200, response.text[:200]
    live = response.json()["plan"]
    assert live["plan_id"] == world["current_plan_id"], live["plan_id"]
    assert live["is_current_version"] is True
    assert live["superseded_by_plan_id"] is None

    # An old notification's deep link opens the replaced version. It is still
    # served — history is readable — but it must SAY it is history.
    response = client.get(f"/api/plans/my/current?plan_id={world['old_plan_id']}", headers=headers)
    assert response.status_code == 200, response.text[:200]
    old = response.json()["plan"]
    assert old["plan_id"] == world["old_plan_id"]
    assert old["status"] == "delivered", "the deliver path is untouched: status stays delivered"
    assert old["is_current_version"] is False, (
        "a replaced plan version was served as the patient's current plan"
    )
    assert old["superseded_by_plan_id"] == world["current_plan_id"], old


def test_the_plan_list_marks_which_version_is_current(world):
    """The history list is where a client decides what to link as history."""
    client = TestClient(app)
    headers = _login(PATP)

    response = client.get("/api/plans/my", headers=headers)
    assert response.status_code == 200, response.text[:200]
    by_id = {item["plan_id"]: item for item in response.json()}
    assert set(by_id) == {world["old_plan_id"], world["current_plan_id"]}, by_id

    assert by_id[world["current_plan_id"]]["is_current_version"] is True
    assert by_id[world["current_plan_id"]]["superseded_by_plan_id"] is None
    assert by_id[world["old_plan_id"]]["is_current_version"] is False
    assert by_id[world["old_plan_id"]]["superseded_by_plan_id"] == world["current_plan_id"]


def test_schedule_status_of_a_replaced_plan_says_it_is_replaced(world):
    """The read that backs the start-date / delay actions must not describe a
    replaced version as something the patient can still schedule."""
    client = TestClient(app)
    headers = _login(PATP)

    response = client.get(f"/api/plans/{world['old_plan_id']}/schedule-status", headers=headers)
    assert response.status_code == 200, response.text[:200]
    body = response.json()
    assert body["is_current_version"] is False, body
    assert body["superseded_by_plan_id"] == world["current_plan_id"], body
    assert body["can_start_now"] is False, (
        "a replaced plan version must never be offered as startable"
    )

    response = client.get(f"/api/plans/{world['current_plan_id']}/schedule-status", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["is_current_version"] is True and body["superseded_by_plan_id"] is None, body


def test_my_active_reports_version_truth_too(world):
    """`/plans/my/active` shares the one detail builder, so it must answer the
    same two fields rather than growing a second, divergent version story."""
    from app.db.database import SessionLocal
    from app.models.rehab_plan import RehabPlan

    db = SessionLocal()
    db.query(RehabPlan).filter(RehabPlan.id == world["current_plan_id"]).update(
        {"status": "active"}
    )
    db.commit()
    db.close()

    client = TestClient(app)
    headers = _login(PATP)
    response = client.get("/api/plans/my/active", headers=headers)
    assert response.status_code == 200, response.text[:200]
    plan = response.json()["plan"]
    assert plan["plan_id"] == world["current_plan_id"]
    assert plan["is_current_version"] is True
    assert plan["superseded_by_plan_id"] is None
