"""A system-admin session reaches no clinical route, and every admin route still works.

Owner requirement (2026-09-29): "System administration does not automatically
become unrestricted clinical access." Reproduced on staging, backend bdc0f7c7,
as admin user 136 (assigned to no patient): /api/patients/1,
/api/patient-medications/1 and /api/patient-vitals/1 answered 200 with the
diagnosis, medications and vitals, while the chart, plans and messages routes
refused the same session. This sweep runs the REAL application with a stubbed
admin identity against a seeded patient whose diagnosis is a sentinel string,
and asserts, per clinical route family, that the admin is refused (403/404)
and that the sentinel never appears in a response. It then asserts the
administrative surface is intact: the admin patient endpoints answer, carry no
diagnosis, refuse one on write, and record administration of a nurse visit
(delete by id) still works without a clinical read.

Routes are resolved by endpoint function name from the app's route table, so
a moved prefix does not silently drop a family from the sweep, and a renamed
endpoint fails loudly here instead of vanishing.
"""

from __future__ import annotations

import re
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.deps.tenant import get_current_clinic_id as tenant_get_current_clinic_id
from app.db.database import Base, SessionLocal, engine, get_db
from app.main import app
from tests.conftest_sqlite_helper import create_all_sqlite_safe

CLINIC = 93701
ADMIN, DOCTOR, NURSE, PATIENT_USER = 93711, 93712, 93714, 93713
PATIENT = 93721
SECRET_DIAGNOSIS = "SYSADMIN-SWEEP-SENTINEL diagnosis"
ALERT_TEXT = "SYSADMIN-SWEEP-SENTINEL pain spike"


_OPENAPI_PATHS = None


def _path(name: str, method: str, **params) -> str:
    """Resolve an endpoint by its function name through the OpenAPI document
    (operationId is ``{name}_api_..._{method}``), the same table the role sweep
    in test_a_role_cannot_reach_another_roles_surface.py walks. The routers are
    included lazily (`_IncludedRouter`), so ``app.routes`` alone does not list them."""
    global _OPENAPI_PATHS
    if _OPENAPI_PATHS is None:
        _OPENAPI_PATHS = app.openapi()["paths"]
    hits = [
        path
        for path, ops in _OPENAPI_PATHS.items()
        for verb, op in ops.items()
        if verb == method.lower() and str(op.get("operationId", "")).startswith(f"{name}_api_")
    ]
    if len(hits) > 1 and params:
        # Two endpoints may share a function name across routers (e.g. the
        # patient app's own /progress and the service hub's per-patient one);
        # the path parameters name the one meant here.
        hits = [h for h in hits if all("{" + key + "}" in h for key in params)]
    assert len(hits) == 1, f"{method} {name!r} resolves to {hits}"
    return re.sub(r"\{(\w+)\}", lambda m: str(params[m.group(1)]), hits[0])


@pytest.fixture()
def world(monkeypatch):
    from app.core import rate_limit
    from app.models.doctor import Doctor
    from app.models.doctor_patient import DoctorPatient
    from app.models.nurse_visit import NurseVisit
    from app.models.patient import Patient
    from app.services import alert_compat as ac
    from tests.support import ensure_patient_row, ensure_referenced_rows

    monkeypatch.setattr(rate_limit.limiter, "enabled", False, raising=False)
    monkeypatch.setattr("app.api.endpoints.fhir.is_enabled", lambda *a, **k: True)

    create_all_sqlite_safe(engine, Base)
    db = SessionLocal()
    ensure_referenced_rows(db, clinic_id=CLINIC, user_id=ADMIN, role="admin")
    ensure_referenced_rows(db, user_id=DOCTOR, role="doctor")
    ensure_referenced_rows(db, user_id=NURSE, role="nurse")
    ensure_patient_row(db, patient_id=PATIENT, clinic_id=CLINIC, user_id=PATIENT_USER)
    patient = db.get(Patient, PATIENT)
    patient.diagnosis = SECRET_DIAGNOSIS
    patient.enrollment_status = "active"
    if db.query(Doctor).filter_by(user_id=DOCTOR).first() is None:
        db.add(Doctor(user_id=DOCTOR, is_verified=True, specialty="neurology"))
    if (
        db.query(DoctorPatient)
        .filter_by(doctor_id=DOCTOR, patient_id=PATIENT, clinic_id=CLINIC)
        .first()
        is None
    ):
        db.add(DoctorPatient(doctor_id=DOCTOR, patient_id=PATIENT, clinic_id=CLINIC, status="active"))
    visit = NurseVisit(
        patient_id=PATIENT,
        patient_name="Sweep Patient",
        patient_address="1 Sentinel Street",
        visit_type="patronage",
        scheduled_date=date.today(),
        scheduled_time="10:00",
        priority="medium",
        status="scheduled",
        assigned_nurse="Nadia Assigned",
        assigned_nurse_user_id=NURSE,
    )
    db.add(visit)
    db.commit()
    ac.create_alert(db, patient_id=PATIENT, type="pain", message=ALERT_TEXT, severity="high")
    db.commit()
    db.refresh(visit)
    try:
        yield SimpleNamespace(db=db, visit_id=visit.id)
    finally:
        db.rollback()
        db.close()


@pytest.fixture()
def admin(world):
    identity = SimpleNamespace(
        id=ADMIN, role="admin", is_active=True, full_name="QA Sysadmin", clinic_id=CLINIC
    )
    app.dependency_overrides[get_db] = lambda: world.db
    app.dependency_overrides[get_current_user] = lambda: identity
    app.dependency_overrides[get_current_clinic_id] = lambda: CLINIC
    app.dependency_overrides[tenant_get_current_clinic_id] = lambda: CLINIC
    client = TestClient(app, raise_server_exceptions=False)
    client.headers.update({"Authorization": "Bearer stub", "X-Clinic-Slug": f"test-clinic-{CLINIC}"})
    try:
        yield client
    finally:
        for dep in (get_db, get_current_user, get_current_clinic_id, tenant_get_current_clinic_id):
            app.dependency_overrides.pop(dep, None)


# Routes WITHOUT a patient path parameter, named by endpoint (a renamed endpoint fails loudly
# in _path). (endpoint function name, method, path params, request kwargs)
NAMED_CLINICAL_ROUTES = [
    ("get_labs_pending_review", "GET", {}, {}),
    ("list_conversations", "GET", {}, {}),
    ("list_alerts", "GET", {}, {}),
    ("get_pending_checkins", "GET", {}, {}),
    ("list_mdt_teams", "GET", {}, {}),
    ("mdt_dashboard", "GET", {}, {}),
    ("search_mdt_patients", "GET", {}, {"params": {"q": ""}}),
    ("search_fhir_observations", "GET", {}, {}),
    ("search_fhir_observations", "GET", {}, {"params": {"patient": PATIENT}}),
    ("get_my_patients", "GET", {}, {}),
    ("list_plan_jobs", "GET", {}, {}),
    ("generate_daily_tasks", "POST", {}, {"params": {"patient_id": PATIENT}}),
    ("enqueue_plan_job", "POST", {}, {"json": {"patient_id": PATIENT}}),
    ("upload_document", "POST", {}, {"data": {"patient_id": PATIENT}}),
]

# The administrative surfaces the tests below assert separately (they answer, without
# clinical content). Every other mounted patient-scoped read is clinical.
_ADMIN_SURFACES = ("/api/admin/", "/api/clinic/", "/api/audit/")


def _patient_scoped_reads() -> list[str]:
    """Every mounted GET whose one path parameter is the patient: derived from the app, so a
    retired route (S4 plan-approval, S9 trajectory/DPI) leaves by construction and a new one
    joins the sweep without anyone listing it."""
    paths = app.openapi()["paths"]
    out = []
    for path, ops in sorted(paths.items()):
        get = ops.get("get")
        if not get or re.findall(r"\{(\w+)\}", path) != ["patient_id"] or path.startswith(_ADMIN_SURFACES):
            continue
        if any(p.get("required") and p.get("in") == "query" for p in get.get("parameters", [])):
            continue
        out.append(path)
    return out


PATIENT_SCOPED_READS = _patient_scoped_reads()


def test_the_derived_sweep_is_not_vacuous():
    assert len(PATIENT_SCOPED_READS) >= 30, PATIENT_SCOPED_READS
    assert "/api/patients/{patient_id}" in PATIENT_SCOPED_READS


@pytest.mark.parametrize("path", PATIENT_SCOPED_READS)
def test_the_system_admin_is_refused_every_patient_scoped_read(admin, path):
    response = admin.get(path.replace("{patient_id}", str(PATIENT)))
    assert response.status_code in (403, 404), f"GET {path} answered {response.status_code}: {response.text[:300]}"
    assert SECRET_DIAGNOSIS not in response.text
    assert ALERT_TEXT not in response.text


def _admin_surface_reads() -> list[str]:
    paths = app.openapi()["paths"]
    return [
        path for path, ops in sorted(paths.items())
        if ops.get("get") and path.startswith(_ADMIN_SURFACES)
        and re.findall(r"\{(\w+)\}", path) == ["patient_id"]
    ]


ADMIN_SURFACE_READS = _admin_surface_reads()


def test_the_admin_surface_sweep_is_not_vacuous():
    assert "/api/clinic/patients/{patient_id}" in ADMIN_SURFACE_READS


@pytest.mark.parametrize("path", ADMIN_SURFACE_READS)
def test_an_administrative_patient_read_carries_no_clinical_content(admin, path):
    """The administrative surfaces may answer the system admin, with administrative fields only.
    2026-10-11: GET /api/clinic/patients/{id} returned the diagnosis to the system admin."""
    response = admin.get(path.replace("{patient_id}", str(PATIENT)))
    assert response.status_code < 500, (path, response.status_code)
    assert SECRET_DIAGNOSIS not in response.text, path
    assert ALERT_TEXT not in response.text, path


def test_the_retired_plan_lifecycle_reads_answer_gone_to_the_admin(admin):
    """S4: /api/plan-approval (pending, versions) is retired on the web API; it answers 410."""
    for path in ("/api/plan-approval/pending", f"/api/plan-approval/versions/{PATIENT}"):
        response = admin.get(path)
        assert response.status_code == 410, (path, response.status_code)
        assert SECRET_DIAGNOSIS not in response.text


CLINICAL_ROUTES = NAMED_CLINICAL_ROUTES


def _ids(route):
    name, method, params, kwargs = route
    return f"{method} {name}" + ("?" + ",".join(kwargs.get("params", {})) if "params" in kwargs else "")


@pytest.mark.parametrize("route", CLINICAL_ROUTES, ids=_ids)
def test_the_system_admin_is_refused_every_clinical_route(admin, route):
    name, method, params, kwargs = route
    response = admin.request(method, _path(name, method, **params), **kwargs)
    assert response.status_code in (403, 404), (
        f"{method} {_path(name, method, **params)} answered {response.status_code}: {response.text[:300]}"
    )
    assert SECRET_DIAGNOSIS not in response.text
    assert ALERT_TEXT not in response.text


def test_the_system_admin_sees_no_nurse_visit_and_no_alert(admin, world):
    listing = admin.get(_path("get_visits", "GET"))
    assert listing.status_code == 200, listing.text[:300]
    assert listing.json() == []
    assert admin.get(_path("get_visit", "GET", visit_id=world.visit_id)).status_code == 404

    inbox = admin.get(_path("inbox_feed", "GET"))
    assert inbox.status_code == 200, inbox.text[:300]
    assert ALERT_TEXT not in inbox.text
    assert SECRET_DIAGNOSIS not in inbox.text


# ─── the administrative surface is intact ───────────────────────────────────


def test_the_admin_patient_endpoints_answer_without_clinical_content(admin):
    detail = admin.get(_path("get_admin_patient_detail", "GET", patient_id=PATIENT))
    assert detail.status_code == 200, detail.text[:300]
    body = detail.json()
    assert body["patient_id"] == PATIENT and body["clinic_id"] == CLINIC
    assert "diagnosis" not in body
    assert SECRET_DIAGNOSIS not in detail.text

    listing = admin.get(_path("list_admin_patients", "GET"), params={"clinic_id": CLINIC})
    assert listing.status_code == 200, listing.text[:300]
    assert PATIENT in {row["patient_id"] for row in listing.json()["patients"]}
    assert SECRET_DIAGNOSIS not in listing.text

    stats = admin.get(_path("get_user_stats", "GET"))
    assert stats.status_code == 200, stats.text[:300]


def test_the_admin_administers_the_enrollment_but_cannot_write_a_diagnosis(admin, world):
    from app.models.patient import Patient

    paused = admin.patch(
        _path("update_admin_patient", "PATCH", patient_id=PATIENT), json={"enrollment_status": "paused"}
    )
    assert paused.status_code == 200, paused.text[:300]
    assert paused.json()["enrollment_status"] == "paused"

    refused = admin.patch(
        _path("update_admin_patient", "PATCH", patient_id=PATIENT), json={"diagnosis": "rewritten"}
    )
    assert refused.status_code == 422, refused.text[:300]
    world.db.expire_all()
    assert world.db.get(Patient, PATIENT).diagnosis == SECRET_DIAGNOSIS

    restored = admin.patch(
        _path("update_admin_patient", "PATCH", patient_id=PATIENT), json={"enrollment_status": "active"}
    )
    assert restored.status_code == 200, restored.text[:300]


def test_record_administration_of_a_nurse_visit_needs_no_clinical_read(admin, world):
    from app.models.nurse_visit import NurseVisit

    # cannot read it ...
    assert admin.get(_path("get_visit", "GET", visit_id=world.visit_id)).status_code == 404
    # ... can still remove the record by id
    deleted = admin.delete(_path("delete_visit", "DELETE", visit_id=world.visit_id))
    assert deleted.status_code == 200, deleted.text[:300]
    assert SECRET_DIAGNOSIS not in deleted.text
    world.db.expire_all()
    assert world.db.get(NurseVisit, world.visit_id) is None


def test_the_system_admin_cannot_write_a_diagnosis_through_the_clinic_routes(admin, world):
    from app.models.patient import Patient

    response = admin.put(f"/api/clinic/patients/{PATIENT}", json={"diagnosis": "Overwritten by sysadmin"})
    assert response.status_code == 403, response.text
    world.db.expire_all()
    assert world.db.get(Patient, PATIENT).diagnosis == SECRET_DIAGNOSIS


def test_one_place_builds_a_clinic_patient_answer():
    """The clinical/administrative split is enforced once: every clinic patient answer is
    built by _clinic_patient_answer, so no other path can copy a diagnosis to the admin."""
    import ast
    import inspect

    from app.api.endpoints import clinic_admin

    builders = []
    for node in ast.walk(ast.parse(inspect.getsource(clinic_admin))):
        if isinstance(node, ast.FunctionDef):
            for call in ast.walk(node):
                if isinstance(call, ast.Call) and getattr(call.func, "id", None) == "ClinicPatientResponse":
                    builders.append(node.name)
    assert builders == ["_clinic_patient_answer"], builders
