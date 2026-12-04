"""Live cross-tenant IDOR/BOLA regression gate.

Complements the STATIC scripts/audit_patient_access.py (which only checks that a
recognised guard *token* appears in each handler) with a BEHAVIOURAL proof: it
drives the real endpoints through TestClient and asserts that a user in clinic A
cannot read or mutate a patient in clinic B via the client-supplied patient_id.

The property proven here does NOT depend on RLS being enabled — it exercises the
APP-LAYER guards (in-handler ownership/clinic checks + query clinic-scoping +
the token↔clinic binding), which must deny cross-tenant access on their own.
A future handler that forgets its guard will make one of these assertions fail.

Covered guard families (one representative route each, plus all mutation verbs):
  * _ensure_doctor_or_admin_access_to_patient  (patients GET/PUT/PATCH/DELETE)
  * _check_patient_manage_access               (patient-medications, allergies)
  * verify_doctor_patient_access               (outcomes, goals)
  * require_clinic_admin + clinic scoping      (clinic/*)
  * verify_caregiver_patient_access            (caregivers/*)
  * clinic-scoped query returns null, no leak  (mdt/teams)

Requires Postgres (real UNIQUE/JSONB + the app engine); skips on SQLite.
"""
from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="cross-tenant IDOR gate requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "IdorGatePass123!"
# phone -> (name, role, clinic slug)
_USERS = {
    "+998915000001": ("Doc A", "doctor", "idorgate-a"),
    "+998915000002": ("Doc B", "doctor", "idorgate-b"),
    "+998915000003": ("CAdm A", "clinic_admin", "idorgate-a"),
    "+998915000004": ("CAdm B", "clinic_admin", "idorgate-b"),
    "+998915000005": ("Care A", "caregiver", "idorgate-a"),
    "+998915000006": ("Care B", "caregiver", "idorgate-b"),
}


@pytest.fixture
def world():
    """Seed two isolated clinics with role-diverse users and patient B data.

    Seeds via SessionLocal (admin/superuser in CI → RLS is bypassed, so the
    denials asserted below come purely from the app-layer guards)."""
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.doctor_patient import DoctorPatient
    from app.models.caregiver import CaregiverLink
    from app.models.mdt import MdtTeam
    from app.models.patient_medication import PatientMedication

    db = SessionLocal()

    def goc(model, defaults=None, **kw):
        o = db.query(model).filter_by(**kw).first()
        if o:
            return o
        o = model(**{**kw, **(defaults or {})})
        db.add(o)
        db.flush()
        return o

    ca = goc(Clinic, slug="idorgate-a", defaults={"name": "IDOR Gate A"})
    cb = goc(Clinic, slug="idorgate-b", defaults={"name": "IDOR Gate B"})

    users = {}
    for phone, (name, role, _slug) in _USERS.items():
        u = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        u.phone = phone
        u.full_name = name
        db.add(u)
        db.flush()
        users[phone] = u

    da, dbu = users["+998915000001"], users["+998915000002"]
    for u in (da, dbu):
        # A real specialty: since the doctor specialty gate (ADD-SPEC-005) a doctor still on
        # the "unspecified" placeholder gets 428 SPECIALTY_REQUIRED on every doctor request,
        # which answered before any tenant guard ran and turned this whole gate red without
        # testing isolation at all.
        goc(Doctor, user_id=u.id, defaults={"is_verified": True, "specialty": "neurology"})
    for u, c in [(da, ca), (dbu, cb),
                 (users["+998915000003"], ca), (users["+998915000004"], cb)]:
        goc(DoctorClinicMembership, doctor_user_id=u.id, clinic_id=c.id,
            defaults={"status": "active"})

    def patient(clinic, phone, name):
        pu = User(role="patient", is_active=True)
        pu.phone = phone
        pu.full_name = name
        db.add(pu)
        db.flush()
        p = Patient(clinic_id=clinic.id, user_id=pu.id, enrollment_status="active",
                    diagnosis=f"dx-{name}")
        db.add(p)
        db.flush()
        return p

    pa = patient(ca, "+998915100001", "Pat A")
    pb = patient(cb, "+998915100002", "Pat B")
    goc(DoctorPatient, doctor_id=da.id, patient_id=pa.id, clinic_id=ca.id, defaults={"status": "active"})
    goc(DoctorPatient, doctor_id=dbu.id, patient_id=pb.id, clinic_id=cb.id, defaults={"status": "active"})
    # Accepted links: an unaccepted invitation grants nothing (backend-o1-caregiver-pending-
    # but-authorized), and the owner baselines below need a caregiver who really has access.
    from datetime import datetime, timezone

    accepted = datetime.now(timezone.utc)
    goc(CaregiverLink, caregiver_user_id=users["+998915000005"].id, patient_id=pa.id,
        defaults={"is_active": True, "caregiver_name": "Care A", "caregiver_phone": "+998915000005",
                  "accepted_at": accepted})
    goc(CaregiverLink, caregiver_user_id=users["+998915000006"].id, patient_id=pb.id,
        defaults={"is_active": True, "caregiver_name": "Care B", "caregiver_phone": "+998915000006",
                  "accepted_at": accepted})
    goc(MdtTeam, patient_id=pb.id, clinic_id=cb.id, defaults={"lead_doctor_id": dbu.id, "is_active": True})
    db.add(PatientMedication(patient_id=pb.id, clinic_id=cb.id, drug_name="TestDrug",
                             medication_name="TestDrug", dose="10mg", frequency="daily"))
    db.commit()
    ids = dict(patient_b=pb.id, clinic_b=cb.id)
    db.close()
    return ids


def _client(phone):
    _name, _role, slug = _USERS[phone]
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"phone": phone, "password": PWD},
               headers={"X-Clinic-Slug": slug})
    assert r.status_code == 200, f"login {phone}: {r.status_code} {r.text[:150]}"
    tok = _session_access_token(r)
    c.cookies.clear()  # Bearer-only: no cookie/CSRF interference
    return c, {"Authorization": f"Bearer {tok}", "X-Clinic-Slug": slug}


# (method, path_template, role, body) — role picks the attacker/owner pair.
_ATT = {"doctor": "+998915000001", "clinic_admin": "+998915000003", "caregiver": "+998915000005"}
_OWN = {"doctor": "+998915000002", "clinic_admin": "+998915000004", "caregiver": "+998915000006"}
_PATIENT = {"name": "Zed", "phone": "+998900000000", "diagnosis": "z"}

_ROUTES = [
    ("GET", "/api/patients/{pid}", "doctor", None),
    ("PUT", "/api/patients/{pid}", "doctor", _PATIENT),
    ("PATCH", "/api/patients/{pid}", "doctor", {}),
    ("DELETE", "/api/patients/{pid}", "doctor", None),
    ("GET", "/api/patient-medications/{pid}", "doctor", None),
    ("POST", "/api/patient-medications/{pid}", "doctor",
     {"drug_name": "X", "medication_name": "X", "dose": "1", "frequency": "daily"}),
    ("GET", "/api/patient-labs/{pid}", "doctor", None),
    ("POST", "/api/patient-vitals/{pid}", "doctor", {"heart_rate": 70}),
    ("GET", "/api/plans/patient/{pid}", "doctor", None),
    ("GET", "/api/evidence-ledger/patient/{pid}", "doctor", None),
    ("GET", "/api/doctor-patient/patient/{pid}", "doctor", None),
    ("GET", "/api/clinic/patients/{pid}", "clinic_admin", None),
    ("PUT", "/api/clinic/patients/{pid}", "clinic_admin", _PATIENT),
    ("GET", "/api/caregivers/patient/{pid}/observations", "caregiver", None),
    # Routes whose owner path previously 500'd (response-model / attribute bugs);
    # asserting owner reaches 2xx here also guards against that regression class.
    ("GET", "/api/patients/{pid}/goals", "doctor", None),
    ("POST", "/api/patients/{pid}/goals", "doctor", {"goal_text": "walk 100m", "category": "mobility"}),
    ("GET", "/api/services/safety/patient/{pid}/pain-trend", "doctor", None),
    ("POST", "/api/outcomes/patient/{pid}/assessments", "doctor",
     {"assessment_type": "pain", "score_value": 5.0}),
]


def _reached(sc):
    # owner "reached the handler" = access deps + in-body guard passed. Body/state
    # codes (400/409/422) only occur after the guard, so they prove access granted.
    return (200 <= sc < 300) or sc in (400, 409, 422)


@pytest.mark.parametrize("method,tmpl,role,body", _ROUTES)
def test_cross_tenant_access_denied(world, method, tmpl, role, body):
    pid = world["patient_b"]
    url = tmpl.format(pid=pid)

    att_c, att_h = _client(_ATT[role])
    own_c, own_h = _client(_OWN[role])

    # Attacker (clinic A) targeting patient B (clinic B) must be denied outright.
    ra = att_c.request(method, url, headers=att_h, json=body)
    assert ra.status_code in (401, 403, 404), (
        f"IDOR: cross-tenant {method} {tmpl} returned {ra.status_code} "
        f"(expected 401/403/404). Body: {ra.text[:200]}"
    )
    assert not (200 <= ra.status_code < 300)

    # Owner (clinic B) must reach the handler — proves the denial above is access
    # control, not an incidental failure that denies everyone.
    ro = own_c.request(method, url, headers=own_h, json=body)
    assert _reached(ro.status_code), (
        f"owner baseline for {method} {tmpl} did not reach handler: "
        f"{ro.status_code} {ro.text[:200]}"
    )


def _seed_visit_for_patient_b(world):
    """Create a nurse visit owned by patient B (clinic B) and return its id."""
    from datetime import date

    from app.models.nurse_visit import NurseVisit

    db = SessionLocal()
    v = NurseVisit(
        patient_id=world["patient_b"],
        patient_name="Pat B",
        patient_address="B-street",
        visit_type="home_rehab",
        scheduled_date=date.today(),
        scheduled_time="10:00",
        assigned_nurse="Nurse B",
        status="scheduled",
        priority="medium",
    )
    db.add(v)
    db.commit()
    vid = v.id
    db.close()
    return vid


# Every {visit_id} object route on nurse-visits — read AND mutation verbs.
# Before the fix these did a bare `NurseVisit.id == visit_id` query with NO
# role/clinic scoping, leaking (and letting a cross-tenant caller mutate) another
# clinic's visit PHI. All must now deny cross-tenant access via the shared
# _visit_access_filter gate.
_VISIT_ROUTES = [
    ("GET", "/api/nurse-visits/{vid}", None),
    ("PATCH", "/api/nurse-visits/{vid}", {"outcome": "hacked"}),
    ("DELETE", "/api/nurse-visits/{vid}", None),
    ("POST", "/api/nurse-visits/{vid}/start", None),
    ("POST", "/api/nurse-visits/{vid}/complete", None),
    ("POST", "/api/nurse-visits/{vid}/vitals", {"heart_rate": 200}),
    ("POST", "/api/nurse-visits/{vid}/location", {"address": "hacked"}),
]


@pytest.mark.parametrize("method,tmpl,body", _VISIT_ROUTES)
def test_nurse_visit_object_route_denied_cross_tenant(world, method, tmpl, body):
    vid = _seed_visit_for_patient_b(world)
    url = tmpl.format(vid=vid)

    att_c, att_h = _client(_ATT["doctor"])  # doctor in clinic A
    # Doctor A is not linked to patient B, so the visit is outside their scope.
    # A cross-tenant object id resolves to no accessible row -> 404 (never 2xx).
    ra = att_c.request(method, url, headers=att_h, json=body)
    assert ra.status_code == 404, (
        f"IDOR/BOLA: cross-tenant {method} {tmpl} returned {ra.status_code} "
        f"(expected 404). Body: {ra.text[:200]}"
    )
    assert not (200 <= ra.status_code < 300)

    # Owner (doctor B) must get past the tenant scope, proving the 404 above is
    # access control and not an incidental failure. Re-seed a fresh visit because a
    # prior mutation verb (DELETE/start/...) may have altered the first one.
    vid_own = _seed_visit_for_patient_b(world)
    own_c, own_h = _client(_OWN["doctor"])
    ro = own_c.request(method, tmpl.format(vid=vid_own), headers=own_h, json=body)
    if method == "GET":
        assert _reached(ro.status_code), (
            f"owner baseline for {method} {tmpl} did not reach handler: "
            f"{ro.status_code} {ro.text[:200]}"
        )
    else:
        # This baseline used to expect the treating doctor to START/COMPLETE/record
        # vitals on/PATCH/DELETE the visit — that was the defect in
        # backend-o3-nurse-visit-write-authorization: read scope was write authority.
        # The doctor now finds the visit in scope (not 404) and is refused the write
        # by the assigned-nurse gate (403), which still proves scoping, not a crash.
        assert ro.status_code == 403 and "assigned to this visit" in ro.text, (
            f"owner baseline for {method} {tmpl}: expected the in-scope write refusal, got "
            f"{ro.status_code} {ro.text[:200]}"
        )


PAT_PWD = "PatObjRoute123!"
# patient-role users (with passwords, so they can log in) for the object-id
# self-service routes that key off {med_id}/{task_id} with no patient_id in path.
_PAT_A = "+998915200001"
_PAT_B = "+998915200002"


@pytest.fixture
def patient_object_world():
    """Two clinics, each with a patient who owns a medication and a daily task.

    Proves the {med_id}/{task_id} object routes (medication take/skip, task
    get/start) resolve the CALLER's own patient and scope the row to it, so a
    patient in clinic A cannot touch clinic B's med/task by guessing its id."""
    from datetime import date

    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.patient import Patient
    from app.models.patient_medication import PatientMedication
    from app.models.rehab_plan import RehabPlan
    from app.models.plan_exercise import PlanExercise
    from app.models.daily_task import DailyTask

    db = SessionLocal()

    def clinic(slug):
        c = db.query(Clinic).filter_by(slug=slug).first()
        if not c:
            c = Clinic(slug=slug, name=slug)
            db.add(c)
            db.flush()
        return c

    def make(slug, phone, tag):
        c = clinic(slug)
        u = User(role="patient", is_active=True, hashed_password=get_password_hash(PAT_PWD))
        u.phone = phone
        u.full_name = f"Pat {tag}"
        db.add(u)
        db.flush()
        p = Patient(clinic_id=c.id, user_id=u.id, enrollment_status="active", diagnosis=f"dx-{tag}")
        db.add(p)
        db.flush()
        med = PatientMedication(patient_id=p.id, clinic_id=c.id, medication_name=f"MED{tag}",
                                drug_name=f"MED{tag}", dose="10mg", frequency="daily", is_active=True)
        db.add(med)
        plan = RehabPlan(patient_id=p.id, clinic_id=c.id, version_number=1, diagnosis=f"dx-{tag}",
                         status="active")
        db.add(plan)
        db.flush()
        ex = PlanExercise(plan_id=plan.id, exercise_name=f"EX{tag}", exercise_id="ex-1")
        db.add(ex)
        db.flush()
        task = DailyTask(patient_id=p.id, plan_id=plan.id, plan_exercise_id=ex.id, clinic_id=c.id,
                         scheduled_date=date.today(), status="pending", exercise_name=f"EX{tag}")
        db.add(task)
        db.flush()
        return {"med_id": med.id, "task_id": task.id}

    make("idorgate-a", _PAT_A, "A")
    b = make("idorgate-b", _PAT_B, "B")
    db.commit()
    db.close()
    return {"med_b": b["med_id"], "task_b": b["task_id"]}


def _patient_client(phone, slug):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"phone": phone, "password": PAT_PWD},
               headers={"X-Clinic-Slug": slug})
    assert r.status_code == 200, f"login {phone}: {r.status_code} {r.text[:150]}"
    tok = _session_access_token(r)
    c.cookies.clear()
    return c, {"Authorization": f"Bearer {tok}", "X-Clinic-Slug": slug}


# {med_id}/{task_id} object routes: no patient_id in path, so the handler MUST
# resolve the caller's own patient and scope the row to it. A cross-tenant id
# must resolve to no accessible row -> 404 (same class as the nurse-visit fix).
_PATIENT_OBJECT_ROUTES = [
    ("POST", "/api/patient-medications/{med_b}/take?slot=10:00"),
    ("POST", "/api/patient-medications/{med_b}/skip?slot=10:00"),
    ("GET", "/api/tasks/{task_b}"),
    ("POST", "/api/tasks/{task_b}/start"),
]


@pytest.mark.parametrize("method,tmpl", _PATIENT_OBJECT_ROUTES)
def test_patient_object_route_denied_cross_tenant(patient_object_world, method, tmpl):
    url = tmpl.format(**{"med_b": patient_object_world["med_b"],
                         "task_b": patient_object_world["task_b"]})
    att_c, att_h = _patient_client(_PAT_A, "idorgate-a")  # patient in clinic A
    ra = att_c.request(method, url, headers=att_h)
    assert ra.status_code == 404, (
        f"IDOR/BOLA: cross-tenant {method} {tmpl} returned {ra.status_code} "
        f"(expected 404). Body: {ra.text[:200]}"
    )
    assert not (200 <= ra.status_code < 300)


def test_mdt_team_not_leaked_cross_tenant(world):
    """mdt/teams is clinic-scoped in its query: the owner sees the team, a
    cross-clinic doctor gets null (never the other clinic's team)."""
    pid = world["patient_b"]
    own_c, own_h = _client(_OWN["doctor"])
    att_c, att_h = _client(_ATT["doctor"])

    ro = own_c.get(f"/api/mdt/teams/patient/{pid}", headers=own_h)
    assert ro.status_code == 200 and ro.json() is not None, ro.text[:200]
    assert ro.json()["patient_id"] == pid

    ra = att_c.get(f"/api/mdt/teams/patient/{pid}", headers=att_h)
    # Either an explicit denial or a null (no cross-clinic team) — never data.
    assert ra.status_code in (401, 403, 404) or ra.json() is None, (
        f"IDOR: cross-tenant mdt team leaked: {ra.status_code} {ra.text[:200]}"
    )
