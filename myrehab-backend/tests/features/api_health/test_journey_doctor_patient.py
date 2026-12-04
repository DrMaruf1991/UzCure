"""End-to-end doctor->patient journey — the core UzCure flow, asserting data
consistency across endpoints (not just 200). Guards two integration bugs this
journey surfaced:

  * GET /api/patients/stats was unreachable — the parameterized
    /api/patients/{patient_id} route (patients_router) was registered before the
    static /stats route (patient_progress_router) at the same prefix, so "stats"
    was parsed as patient_id -> 422. Fixed by ordering the static-path router
    first in app/main.py.
  * GET /api/checkin/today returned the patient's logged pain/fatigue/mood/notes
    as null (the handler never populated the fields its model declares) and
    dropped the computed flare_type/recommended_action. Fixed by populating them
    from the day's log.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="journey smoke requires Postgres",
    ),
]

from fastapi.testclient import TestClient

# Schedule tasks on the clinic-local date (Asia/Tashkent) that /sessions/today
# reads — using the server's UTC date.today() made this fail after 19:00 UTC
# (past midnight in Tashkent), when the endpoint looks for tomorrow's tasks.
from app.core.clinic_time import clinic_today
from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "Journey123!"
ADMP, DOCP = "+998953000002", "+998953000001"
SLUG = "journey_gate"


@pytest.fixture
def world():
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership

    db = SessionLocal()

    def user(phone, role):
        u = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        u.phone = phone
        u.full_name = role
        db.add(u)
        db.flush()
        return u

    c = Clinic(slug=SLUG, name=SLUG)
    db.add(c)
    db.flush()
    adm = user(ADMP, "clinic_admin")
    db.add(DoctorClinicMembership(doctor_user_id=adm.id, clinic_id=c.id, status="active"))
    doc = user(DOCP, "doctor")
    # A signed-in doctor has chosen a specialty (ADD-SPEC-005); without one every
    # doctor request is held with 428 and this test would not reach what it checks.
    db.add(
        Doctor(
            user_id=doc.id,
            is_verified=True,
            specialty="rehabilitation",
            specialty_status="verified",
        )
    )
    db.add(DoctorClinicMembership(doctor_user_id=doc.id, clinic_id=c.id, status="active"))
    db.commit()
    ids = {"clinic_id": c.id, "doctor_id": doc.id}
    db.close()
    return ids


def _login(phone):
    c = TestClient(app)
    r = c.post(
        "/api/auth/login", json={"phone": phone, "password": PWD}, headers={"X-Clinic-Slug": SLUG}
    )
    assert r.status_code == 200, f"login {phone}: {r.text[:150]}"
    c.cookies.clear()
    return {"Authorization": f"Bearer {_session_access_token(r)}", "X-Clinic-Slug": SLUG}


def test_doctor_patient_journey(world):
    cl = TestClient(app)
    ADM = _login(ADMP)
    DOC = _login(DOCP)

    # 1. clinic-admin onboards a patient assigned to the doctor
    r = cl.post(
        "/api/clinic/patients",
        headers=ADM,
        json={
            "full_name": "Journey Patient",
            "phone": "+998953000003",
            "diagnosis": "low back pain",
            "doctor_id": world["doctor_id"],
        },
    )
    assert r.status_code in (200, 201), f"onboard: {r.status_code} {r.text[:160]}"
    patient_id = r.json().get("patient_id") or r.json().get("id")
    assert patient_id, f"no patient id in {r.text[:160]}"

    # 2. patient appears in the clinic list
    r = cl.get("/api/clinic/patients", headers=ADM)
    assert r.status_code == 200
    body = r.json()
    rows = body.get("patients", body) if isinstance(body, dict) else body
    assert any((x.get("id") or x.get("patient_id")) == patient_id for x in rows), (
        "patient not in clinic list"
    )

    # give the onboarded patient a password so they can log in
    from app.models.patient import Patient
    from app.models.user import User
    from app.models.rehab_plan import RehabPlan
    from app.models.plan_exercise import PlanExercise
    from app.models.daily_task import DailyTask

    db = SessionLocal()
    p = db.query(Patient).get(patient_id)
    pat_user = db.query(User).get(p.user_id)
    pat_phone = pat_user.phone
    pat_user.hashed_password = get_password_hash(PWD)
    pat_user.is_active = True
    # 3b. seed a plan + exercise + today's tasks (simulate plan delivery; no LLM)
    plan = RehabPlan(
        patient_id=patient_id,
        clinic_id=world["clinic_id"],
        version_number=1,
        diagnosis="low back pain",
        status="active",
    )
    db.add(plan)
    db.flush()
    ex = PlanExercise(plan_id=plan.id, exercise_name="Bridge", exercise_id="ex-bridge")
    db.add(ex)
    db.flush()
    for _ in range(3):
        db.add(
            DailyTask(
                patient_id=patient_id,
                plan_id=plan.id,
                plan_exercise_id=ex.id,
                clinic_id=world["clinic_id"],
                scheduled_date=clinic_today(),
                status="pending",
                exercise_name="Bridge",
            )
        )
    db.commit()
    plan_id = plan.id
    task_ids = [t.id for t in db.query(DailyTask).filter(DailyTask.patient_id == patient_id).all()]
    db.close()

    # 3. baseline create + read-back
    r = cl.post(
        "/api/baseline/",
        headers=DOC,
        json={
            "patient_id": patient_id,
            "primary_diagnosis": "low back pain",
            "functional_level": "independent",
        },
    )
    assert r.status_code == 200, f"baseline: {r.status_code} {r.text[:160]}"
    r = cl.get(f"/api/baseline/patient/{patient_id}", headers=DOC)
    assert r.status_code == 200 and r.json().get("primary_diagnosis") == "low back pain"

    PAT = _login(pat_phone)

    # 4. patient sees today's 3 tasks, none complete
    r = cl.get("/api/sessions/today", headers=PAT)
    t = r.json()
    assert r.status_code == 200 and t.get("total_tasks") == 3 and t.get("completed") == 0, str(t)[
        :160
    ]

    # 5. patient completes one task -> reflected
    r = cl.post(f"/api/tasks/{task_ids[0]}/start", headers=PAT, json={})
    assert r.status_code == 200, r.text[:160]
    r = cl.post(
        "/api/sessions/complete",
        headers=PAT,
        json={
            "tasks": [
                {
                    "task_id": task_ids[0],
                    "completed_sets": 3,
                    "completed_reps": 10,
                }
            ],
            "session_duration_minutes": 10,
        },
    )
    assert r.status_code == 200 and r.json().get("tasks_completed") == 1, r.text[:160]
    t = cl.get("/api/sessions/today", headers=PAT).json()
    assert t.get("completed") == 1 and t.get("pending") == 2, str(t)[:160]

    # 6. patient daily checkin -> /today reflects the logged values (regression:
    #    these were always null)
    r = cl.post(
        "/api/checkin/daily",
        headers=PAT,
        json={"pain_score": 3, "fatigue_level": "low", "felt_safe": True, "mood_score": 4},
    )
    assert r.status_code in (200, 201), r.text[:160]
    ct = cl.get("/api/checkin/today", headers=PAT).json()
    assert (
        ct.get("has_checked_in") is True and ct.get("pain_score") == 3 and ct.get("mood_score") == 4
    ), f"checkin/today did not reflect logged values: {ct}"

    # 7. patient-scoped views all resolve (regression: /api/patients/stats was
    #    shadowed by /{patient_id} -> 422)
    for path in (
        "/api/dashboard/progress",
        "/api/dashboard/streak",
        "/api/patient/progress",
        "/api/patients/stats",
    ):
        r = cl.get(path, headers=PAT)
        assert r.status_code == 200, f"{path}: {r.status_code} {r.text[:120]}"

    # 8. clinic-admin sees patient detail; doctor sees feedback views
    assert cl.get(f"/api/clinic/patients/{patient_id}", headers=ADM).status_code == 200
    assert cl.get(f"/api/plans/feedback/history/{plan_id}", headers=DOC).status_code == 200
    assert cl.get(f"/api/plans/feedback/trends/{plan_id}", headers=DOC).status_code == 200
