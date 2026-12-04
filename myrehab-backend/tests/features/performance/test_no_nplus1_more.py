"""N+1 regression guard — extended coverage.

Complements test_no_nplus1.py (clinic patients/doctors, mdt teams) by locking the
constant-query property for two more scaling dimensions, verified clean when
written:

  * collection endpoints that scale with the NUMBER of entities — a doctor's
    patients, the doctor-patient clinic list, nurse visits, and the nurse's
    patient roster;
  * single-patient endpoints that scale with ONE patient's own row count —
    today's sessions, dashboard today, check-in history, and vitals.

Each asserts the SQL statement count does not grow between a small and a large
seed (a small tolerance absorbs constant per-request auth/RLS variance). If a
future change reintroduces a per-row query, the large count jumps and this fails.

Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="N+1 gate requires Postgres",
    ),
]

from datetime import date, timedelta

from sqlalchemy import event
from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal, engine
from app.main import app

PWD = "NplusMore123!"
_TOLERANCE = 3


def _seed_entities(slug, n, base):
    """Clinic with a measuring doctor assigned ALL n patients (+plan), a nurse
    with n visits, and n mdt teams. Returns {doc, nurse} login phones."""
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.doctor_patient import DoctorPatient
    from app.models.rehab_plan import RehabPlan
    from app.models.nurse_visit import NurseVisit

    db = SessionLocal()

    def ph(i):
        return f"+998{base * 10_000_000 + i:09d}"

    def user(phone, name, role):
        u = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        u.phone = phone
        u.full_name = name
        db.add(u)
        db.flush()
        return u

    c = Clinic(slug=slug, name=slug)
    db.add(c)
    db.flush()
    nurse = user(ph(3), "Nora Nurse", "nurse")
    db.add(DoctorClinicMembership(doctor_user_id=nurse.id, clinic_id=c.id, status="active"))
    mdoc = user(ph(4), "MDoc", "doctor")
    # A signed-in doctor has chosen a specialty (ADD-SPEC-005); without one every
    # doctor request is held with 428 and this test would not reach what it checks.
    db.add(
        Doctor(
            user_id=mdoc.id,
            is_verified=True,
            specialty="rehabilitation",
            specialty_status="verified",
        )
    )
    db.add(DoctorClinicMembership(doctor_user_id=mdoc.id, clinic_id=c.id, status="active"))
    for i in range(n):
        pu = user(ph(1000 + i), f"Pat{i}", "patient")
        p = Patient(clinic_id=c.id, user_id=pu.id, enrollment_status="active", diagnosis="dx")
        db.add(p)
        db.flush()
        db.add(DoctorPatient(doctor_id=mdoc.id, patient_id=p.id, clinic_id=c.id, status="active"))
        db.add(
            RehabPlan(
                patient_id=p.id,
                clinic_id=c.id,
                version_number=1,
                diagnosis="dx",
                status="active",
                doctor_id=mdoc.id,
            )
        )
        db.add(
            NurseVisit(
                patient_id=p.id,
                patient_name=f"Pat{i}",
                patient_address="x",
                visit_type="home_rehab",
                scheduled_date=date.today(),
                scheduled_time="10:00",
                assigned_nurse="Nora Nurse",
                assigned_nurse_user_id=nurse.id,
                status="scheduled",
                priority="medium",
            )
        )
    db.commit()
    db.close()
    return {"doc": ph(4), "nurse": ph(3)}


def _seed_one_patient(slug, n, base):
    """Clinic + one patient with n daily_tasks (today), n daily_logs, n vitals.
    Returns {pat, doc} login phones + patient_id."""
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.doctor_patient import DoctorPatient
    from app.models.rehab_plan import RehabPlan
    from app.models.plan_exercise import PlanExercise
    from app.models.daily_task import DailyTask
    from app.models.daily_log import DailyLog
    from app.models.patient_vital_sign import PatientVitalSign

    db = SessionLocal()

    def ph(i):
        return f"+998{base * 10_000_000 + i:09d}"

    def user(phone, name, role):
        u = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        u.phone = phone
        u.full_name = name
        db.add(u)
        db.flush()
        return u

    c = Clinic(slug=slug, name=slug)
    db.add(c)
    db.flush()
    doc = user(ph(1), "MDoc", "doctor")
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
    pu = user(ph(3), "Pat", "patient")
    p = Patient(clinic_id=c.id, user_id=pu.id, enrollment_status="active", diagnosis="dx")
    db.add(p)
    db.flush()
    db.add(DoctorPatient(doctor_id=doc.id, patient_id=p.id, clinic_id=c.id, status="active"))
    plan = RehabPlan(
        patient_id=p.id,
        clinic_id=c.id,
        version_number=1,
        diagnosis="dx",
        status="active",
        doctor_id=doc.id,
    )
    db.add(plan)
    db.flush()
    ex = PlanExercise(plan_id=plan.id, exercise_name="E", exercise_id="ex-1")
    db.add(ex)
    db.flush()
    for i in range(n):
        db.add(
            DailyTask(
                patient_id=p.id,
                plan_id=plan.id,
                plan_exercise_id=ex.id,
                clinic_id=c.id,
                scheduled_date=date.today(),
                status="pending",
                exercise_name=f"E{i}",
            )
        )
        db.add(
            DailyLog(
                patient_id=p.id,
                log_date=date.today() - timedelta(days=i + 1),
                pain_score=3,
                tasks_assigned=2,
                tasks_completed=1,
            )
        )
        db.add(
            PatientVitalSign(patient_id=p.id, heart_rate=70 + i, systolic_bp=120, diastolic_bp=80)
        )
    db.commit()
    pid = p.id
    db.close()
    return {"pat": ph(3), "doc": ph(1), "patient_id": pid}


def _client(phone, slug):
    c = TestClient(app)
    r = c.post(
        "/api/auth/login", json={"phone": phone, "password": PWD}, headers={"X-Clinic-Slug": slug}
    )
    assert r.status_code == 200, r.text[:200]
    c.cookies.clear()
    return c, {"Authorization": f"Bearer {_session_access_token(r)}", "X-Clinic-Slug": slug}


def _count(client, hdr, url):
    n = {"c": 0}

    def _l(conn, cur, stmt, params, ctx, many):
        n["c"] += 1

    event.listen(engine, "after_cursor_execute", _l)
    try:
        r = client.request("GET", url, headers=hdr)
        assert r.status_code == 200, f"{url}: {r.status_code} {r.text[:150]}"
    finally:
        event.remove(engine, "after_cursor_execute", _l)
    return n["c"]


def test_entity_list_endpoints_constant_in_n():
    s = _seed_entities("npm_e_s", 3, 1)
    lg = _seed_entities("npm_e_l", 18, 2)
    cases = [
        ("doc", "/api/doctor/patients"),
        ("doc", "/api/doctor-patient/clinic-patients"),
        ("nurse", "/api/nurse-visits/"),
        ("nurse", "/api/nurse/patients"),
    ]
    cs = {k: _client(v, "npm_e_s") for k, v in s.items()}
    cl = {k: _client(v, "npm_e_l") for k, v in lg.items()}
    for role, url in cases:
        ns = _count(*cs[role], url)
        nl = _count(*cl[role], url)
        assert nl <= ns + _TOLERANCE, f"N+1 on {url}: {ns} (3) -> {nl} (18)"


def test_single_patient_list_endpoints_constant_in_n():
    s = _seed_one_patient("npm_p_s", 3, 3)
    lg = _seed_one_patient("npm_p_l", 18, 4)
    cs_pat = _client(s["pat"], "npm_p_s")
    cl_pat = _client(lg["pat"], "npm_p_l")
    cs_doc = _client(s["doc"], "npm_p_s")
    cl_doc = _client(lg["doc"], "npm_p_l")
    for url in (
        "/api/sessions/today",
        "/api/dashboard/today",
        "/api/checkin/history",
        "/api/patient-vitals/my",
        "/api/patient/plan",
    ):
        ns = _count(*cs_pat, url)
        nl = _count(*cl_pat, url)
        assert nl <= ns + _TOLERANCE, f"N+1 on {url}: {ns} (3) -> {nl} (18)"
    ns = _count(*cs_doc, f"/api/patient-vitals/{s['patient_id']}")
    nl = _count(*cl_doc, f"/api/patient-vitals/{lg['patient_id']}")
    assert nl <= ns + _TOLERANCE, f"N+1 on /api/patient-vitals/{{id}}: {ns} (3) -> {nl} (18)"
