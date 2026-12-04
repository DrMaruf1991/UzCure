"""End-to-end caregiver and nurse journeys — the two non-doctor/patient roles,
asserting data consistency across endpoints (not just 200).

Caregiver: linked to a patient -> sees them in my-patients/dashboard/tasks ->
logs an assisted task (task becomes completed) -> records an observation
(read-back reflects it).
Nurse: creates a home visit assigned to themselves by name -> start -> record
vitals -> complete -> the visit appears in their list and the patient appears in
their roster (proves the assigned_nurse -> assigned_nurse_user_id FK linkage).

Both flows were verified correct end-to-end when this test was written; it guards
against regressions in these less-trafficked paths. Requires Postgres; skips on
SQLite.
"""
from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="caregiver/nurse journey requires Postgres",
    ),
]

from datetime import date, datetime, timezone

from app.core.clinic_time import clinic_today

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "CgNurse123!"
DOCP, PATP, CGP, NURSEP = "+998955000001", "+998955000003", "+998955000004", "+998955000005"
SLUG = "cgn_gate"
NURSE_NAME = "Nora Nurse"


@pytest.fixture
def world():
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.doctor_patient import DoctorPatient
    from app.models.rehab_plan import RehabPlan
    from app.models.plan_exercise import PlanExercise
    from app.models.daily_task import DailyTask
    from app.models.caregiver import CaregiverLink
    from app.models.territory import (
        CareOrganization,
        CareOrganizationMember,
        TerritorialAssignment,
        Territory,
        TerritoryLevel,
    )

    db = SessionLocal()

    def mk(ph, role, name=None):
        u = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        u.phone = ph
        u.full_name = name or role
        db.add(u)
        db.flush()
        return u

    c = Clinic(slug=SLUG, name=SLUG)
    db.add(c)
    db.flush()
    doc = mk(DOCP, "doctor")
    db.add(Doctor(user_id=doc.id, is_verified=True))
    db.add(DoctorClinicMembership(doctor_user_id=doc.id, clinic_id=c.id, status="active"))
    pu = mk(PATP, "patient")
    p = Patient(clinic_id=c.id, user_id=pu.id, enrollment_status="active", diagnosis="low back pain")
    db.add(p)
    db.flush()
    db.add(DoctorPatient(doctor_id=doc.id, patient_id=p.id, clinic_id=c.id, status="active"))
    plan = RehabPlan(patient_id=p.id, clinic_id=c.id, version_number=1, diagnosis="low back pain",
                     status="active")
    db.add(plan)
    db.flush()
    ex = PlanExercise(plan_id=plan.id, exercise_name="Bridge", exercise_id="ex-bridge")
    db.add(ex)
    db.flush()
    for _ in range(3):
        db.add(DailyTask(patient_id=p.id, plan_id=plan.id, plan_exercise_id=ex.id, clinic_id=c.id,
                         # The product reads "today" in the clinic's zone (clinic_today);
                         # date.today() is the container's UTC date and differs from it
                         # every evening after 19:00 UTC, when this journey found no task.
                         scheduled_date=clinic_today(), status="pending", exercise_name="Bridge"))
    cg = mk(CGP, "caregiver")
    db.add(CaregiverLink(patient_id=p.id, caregiver_user_id=cg.id, caregiver_name="CG",
                         relation_type="family", is_active=True,
                         accepted_at=datetime.now(timezone.utc), can_view_progress=True,
                         can_log_exercises=True, can_view_observations=True, can_receive_alerts=True))
    nurse = mk(NURSEP, "nurse", NURSE_NAME)
    db.add(DoctorClinicMembership(doctor_user_id=nurse.id, clinic_id=c.id, status="active"))
    db.flush()
    # 6b6381c3: nurse access is visit-scoped OR territorial. This is the FIRST
    # visit for this patient, so no NurseVisit row can exist yet — the nurse
    # needs an active territorial assignment to create it at all
    # (app/api/deps/territorial_access.py), mirroring
    # app/seeds/seed_test_users.py::_ensure_gp_territorial_access.
    level = TerritoryLevel(code=f"{SLUG}_level", label="Demo catchment", depth=99, is_reportable=False)
    db.add(level)
    db.flush()
    territory = Territory(
        code=f"{SLUG}_territory", name="Demo territory", level_id=level.id,
        settlement_type="rural", is_active=True,
    )
    db.add(territory)
    db.flush()
    org = CareOrganization(
        code=f"{SLUG}_org", name="Demo family practice", territory_id=territory.id,
        org_type="family_practice", is_active=True,
    )
    db.add(org)
    db.flush()
    db.add(CareOrganizationMember(
        organization_id=org.id, user_id=nurse.id, member_role="patronage_nurse", is_active=True,
    ))
    db.add(TerritorialAssignment(
        patient_id=p.id, territory_id=territory.id, organization_id=org.id,
        nurse_user_id=nurse.id, handover_state="treatment_center", status="active",
        resolved_by="imported",
    ))
    db.commit()
    task_ids = [t.id for t in db.query(DailyTask).filter(DailyTask.patient_id == p.id).all()]
    ids = {"patient_id": p.id, "plan_id": plan.id, "task_ids": task_ids}
    db.close()
    return ids


def _login(phone):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"phone": phone, "password": PWD},
               headers={"X-Clinic-Slug": SLUG})
    assert r.status_code == 200, f"login {phone}: {r.text[:150]}"
    c.cookies.clear()
    return {"Authorization": f"Bearer {_session_access_token(r)}", "X-Clinic-Slug": SLUG}


def test_caregiver_journey(world):
    cl = TestClient(app)
    CG = _login(CGP)
    pid, task_ids = world["patient_id"], world["task_ids"]

    r = cl.get("/api/caregivers/my-patients", headers=CG)
    assert r.status_code == 200
    rows = r.json()
    rows = rows.get("patients", rows) if isinstance(rows, dict) else rows
    assert any((x.get("id") or x.get("patient_id")) == pid for x in rows), "patient not in caregiver list"

    assert cl.get("/api/caregivers/dashboard", headers=CG).status_code == 200
    visible_tasks = cl.get("/api/caregivers/tasks/today", headers=CG)
    assert visible_tasks.status_code == 200
    assert {row["id"] for row in visible_tasks.json()} == set(task_ids)

    # Read authority is independent from an active relationship: revoking
    # exercise visibility must immediately remove every task from this feed.
    from app.models.caregiver import CaregiverLink
    permission_db = SessionLocal()
    link = permission_db.query(CaregiverLink).filter(CaregiverLink.patient_id == pid).one()
    link.can_view_exercises = False
    permission_db.commit()
    permission_db.close()
    denied_tasks = cl.get("/api/caregivers/tasks/today", headers=CG)
    assert denied_tasks.status_code == 200
    assert denied_tasks.json() == []

    permission_db = SessionLocal()
    link = permission_db.query(CaregiverLink).filter(CaregiverLink.patient_id == pid).one()
    link.can_view_exercises = True
    permission_db.commit()
    permission_db.close()
    progress = cl.get(f"/api/caregivers/patient/{pid}/progress", headers=CG)
    assert progress.status_code == 200
    assert progress.json() == {
        "patient_id": pid,
        "current_streak": 0,
        "total_points": 0,
        "level": 1,
        "recent_compliance": {"completed": 0, "total": 3, "rate": 0.0},
    }

    # log an assisted task -> task becomes completed
    r = cl.post(f"/api/caregivers/patient/{pid}/task/{task_ids[0]}/log", headers=CG,
                json={"assistance_level": "moderate", "completed_sets": 3, "completed_reps": 10,
                      "pain_level_before": 2, "pain_level_after": 3, "difficulty_rating": 2})
    assert r.status_code in (200, 201), r.text[:160]
    from sqlalchemy import text
    v = SessionLocal()
    status = v.execute(text("SELECT status FROM daily_tasks WHERE id=:i"), {"i": task_ids[0]}).scalar()
    v.close()
    assert status == "completed", f"assisted task not completed: {status}"

    # observation add + read-back
    r = cl.post(f"/api/caregivers/patient/{pid}/observations", headers=CG,
                json={"observation_date": date.today().isoformat(), "observation_text": "patient did well"})
    assert r.status_code in (200, 201), r.text[:160]
    r = cl.get(f"/api/caregivers/patient/{pid}/observations", headers=CG)
    assert r.status_code == 200 and "did well" in r.text
    assert cl.get("/api/caregivers/my/alerts", headers=CG).status_code == 200


def test_nurse_journey(world):
    cl = TestClient(app)
    NURSE = _login(NURSEP)
    pid = world["patient_id"]

    assert cl.get("/api/nurse/patients", headers=NURSE).status_code == 200

    r = cl.post("/api/nurse-visits/", headers=NURSE,
                json={"patient_id": pid, "patient_name": "Pat", "patient_address": "123 St",
                      "visit_type": "home_rehab", "scheduled_date": date.today().isoformat(),
                      "scheduled_time": "10:00", "assigned_nurse": NURSE_NAME})
    assert r.status_code in (200, 201), f"create visit: {r.status_code} {r.text[:160]}"
    visit_id = r.json().get("id") or r.json().get("visit_id")
    assert visit_id, r.text[:160]

    assert cl.post(f"/api/nurse-visits/{visit_id}/start", headers=NURSE, json={}).status_code in (200, 201)
    r = cl.post(f"/api/nurse-visits/{visit_id}/vitals", headers=NURSE,
                json={"blood_pressure": "120/80", "heart_rate": 72, "temperature": 36.6,
                      "oxygen_saturation": 98, "pain_level": 2})
    assert r.status_code in (200, 201), r.text[:160]
    assert cl.post(f"/api/nurse-visits/{visit_id}/complete", headers=NURSE, json={}).status_code in (200, 201)

    r = cl.get(f"/api/nurse-visits/{visit_id}", headers=NURSE)
    assert r.status_code == 200 and r.json().get("status") == "completed"

    # the created visit is visible to the assigned nurse (assigned_nurse -> FK link)
    lv = cl.get("/api/nurse-visits/", headers=NURSE).json()
    assert any(v.get("id") == visit_id for v in lv), "created visit not in nurse's list (FK link broken)"
    # and the patient now appears in the nurse's roster (derived from visits)
    npl = cl.get("/api/nurse/patients", headers=NURSE).json()
    assert any((x.get("patient_id") or x.get("id")) == pid for x in npl), "patient not in nurse roster"
    assert cl.get("/api/checkin/pending", headers=NURSE).status_code == 200


def test_nurse_caseload_rejects_non_nurse_even_with_matching_legacy_name(world):
    from app.models.user import User

    db = SessionLocal()
    patient_user = db.query(User).filter(User.phone_hash.isnot(None), User.role == "patient").first()
    assert patient_user is not None
    patient_user.full_name = NURSE_NAME
    db.commit()
    db.close()

    patient_headers = _login(PATP)
    response = TestClient(app).get("/api/nurse/patients", headers=patient_headers)
    assert response.status_code == 403
