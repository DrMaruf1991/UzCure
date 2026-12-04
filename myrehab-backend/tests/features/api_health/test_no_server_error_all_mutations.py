"""Whole-API no-5xx gate for mutation endpoints (POST/PUT/PATCH/DELETE).

Companion to test_no_server_error_all_gets.py. A live sweep of every mutation
route surfaced 13 that returned 500 on every call — the same response_model-vs-
handler mismatch class (plus a handler calling a service with a missing required
arg, and one importing a since-removed seeder). Fixed at the root; this gate
freezes the class:

  drive every mutation with a minimal valid body (built from the route's OpenAPI
  requestBody) and each role, and assert NONE returns a server error (>=500,
  except intentional 503). Invalid minimal bodies legitimately yield 400/422 and
  auth/data gaps yield 401/403/404/409 — none of those are failures; only 5xx is.

Account-destructive routes (gdpr delete, logout, deactivate) are excluded so the
authenticated session stays valid for the whole sweep — they are covered
separately in tests/features/samd. Requires Postgres; skips on SQLite.
"""
from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="whole-API mutation gate requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "MutGate123!"
DOC, ADM, PAT = "+998949000001", "+998949000002", "+998949000003"
SLUG = "mut_gate"
# routes whose success erases/deactivates the acting identity — excluded so the
# session stays valid across the sweep (covered separately).
_DESTRUCTIVE = ("/api/gdpr/delete", "/logout", "/deactivate", "/api/account")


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


def _build_body(schema, comps, depth=0):
    if depth > 6 or not isinstance(schema, dict):
        return "x"
    if "$ref" in schema:
        return _build_body(comps.get(schema["$ref"].split("/")[-1], {}), comps, depth + 1)
    if "anyOf" in schema or "oneOf" in schema:
        opts = [o for o in schema.get("anyOf", schema.get("oneOf", [])) if o.get("type") != "null"]
        return _build_body(opts[0], comps, depth + 1) if opts else None
    t = schema.get("type")
    if t == "object" or "properties" in schema:
        props = schema.get("properties", {})
        req = schema.get("required", list(props.keys()))
        return {k: _build_body(props[k], comps, depth + 1) for k in req if k in props}
    if t == "array":
        return []
    if t == "integer":
        return 1
    if t == "number":
        return 1.0
    if t == "boolean":
        return True
    if schema.get("enum"):
        return schema["enum"][0]
    if schema.get("format") == "date":
        return "2026-01-01"
    if schema.get("format") == "date-time":
        return "2026-01-01T00:00:00"
    return "x"


def _fill(path, ids):
    subs = {
        "{patient_id}": str(ids["patient_id"]), "{plan_id}": str(ids["plan_id"]),
        "{clinic_id}": str(ids["clinic_id"]), "{doctor_id}": str(ids["doctor_id"]),
        "{user_id}": str(ids["patient_id"]), "{doctor_user_id}": str(ids["doctor_id"]),
        "{task_id}": "1", "{med_id}": "1", "{vital_id}": "1", "{cert_id}": "1",
        "{specialty}": "physiotherapy", "{condition_or_phase}": "acute", "{category}": "msk",
        "{condition}": "low_back_pain", "{exercise_code}": "squat", "{exercise_id}": "ex-001",
        "{notification_id}": "1", "{session_id}": "1", "{audit_id}": "1", "{goal_id}": "1",
        "{alert_id}": "1", "{message_id}": "1", "{team_id}": "1", "{meeting_id}": "1",
        "{note_id}": "1", "{assessment_id}": "1", "{id}": "1", "{link_id}": "1",
        "{visit_id}": "1", "{event_id}": "1", "{pmid}": "1", "{flag_name}": "x",
        "{slug}": SLUG, "{token}": "x", "{code}": "x", "{name}": "x", "{key}": "x",
        "{condition_icd10}": "M54.5", "{exercise_type}": "squat", "{transaction_id}": "1",
    }
    for k, v in subs.items():
        path = path.replace(k, v)
    return path


def _target_mutations():
    for path, ops in app.openapi()["paths"].items():
        if any(d in path for d in _DESTRUCTIVE):
            continue
        for method, op in ops.items():
            if method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
                yield method.upper(), path, op


def _reactivate_all():
    """Some admin mutations deactivate a user by id (and a filled {user_id}/{id}
    can land on one of our three). Reactivate them so the sweep keeps full
    coverage instead of getting 401s for the rest of the run."""
    from app.core.encryption import hash_field
    from app.models.user import User

    db = SessionLocal()
    for ph in (DOC, ADM, PAT):
        u = db.query(User).filter(User.phone_hash == hash_field(ph)).first()
        if u and not u.is_active:
            u.is_active = True
    db.commit()
    db.close()


def test_no_server_error_on_any_mutation(world):
    sch = app.openapi()
    comps = sch.get("components", {}).get("schemas", {})
    phones = {"admin": ADM, "doctor": DOC, "patient": PAT}
    clients = {r: _client(p) for r, p in phones.items()}
    failures = []
    for method, path, op in _target_mutations():
        url = _fill(path, world)
        rb = op.get("requestBody")
        body = {}
        if rb:
            js = rb.get("content", {}).get("application/json", {}).get("schema")
            body = _build_body(js, comps) if js else {}
        for role in ("admin", "doctor", "patient"):
            c, h = clients[role]
            sc = c.request(method, url, headers=h,
                           json=(body if method != "DELETE" else None)).status_code
            if sc == 401:  # session invalidated by an earlier mutation — recover
                _reactivate_all()
                clients[role] = _client(phones[role])
                c, h = clients[role]
                sc = c.request(method, url, headers=h,
                               json=(body if method != "DELETE" else None)).status_code
            if sc >= 500 and sc != 503:
                failures.append(f"{sc} [{role}] {method} {path}")
    assert not failures, (
        "Mutation endpoints returned a server error (response_model / handler "
        "mismatch class). Fix each at the root:\n  " + "\n  ".join(sorted(set(failures)))
    )
