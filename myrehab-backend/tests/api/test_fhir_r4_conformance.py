"""The FHIR gateway must emit payloads a FHIR client can actually parse.

`test_fhir_capability_matches_gate.py` pins WHICH resources the server
advertises. This file pins what comes back when you ask for one, because the
two are independent failures: every route below answered 200 and was declared
in the CapabilityStatement while emitting documents the R4 spec rejects.

Validated live 2026-09-16 against fhir.resources 7.1.0 (R4B models) on
PostgreSQL 16 with real rows. Each test below names the exact violation that
validator reported, so the assertions are the spec's judgement rather than
this file's opinion, and no FHIR library is needed at run time.

Two of the six were not conformance issues at all but live faults:

  * `/Observation?patient=N` raised TypeError -> 500 for EVERY caller, because
    `_verify_patient_access` takes four arguments and was passed three. The
    route has no other supported use: without `patient` a non-admin is refused
    outright, so the entire resource was unreachable to the doctors it exists
    for.
  * the same route took no clinic dependency and filtered `rehab_progress` by
    nothing, so an admin read every clinic's observations. Proven by returning
    another tenant's patient.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.deps.tenant import get_current_clinic_id, get_optional_current_user
from app.api.endpoints.fhir import router as fhir_router
from app.db.database import Base, SessionLocal, engine, get_db
from tests.conftest_sqlite_helper import create_all_sqlite_safe

CLINIC_A, CLINIC_B = 90801, 90802
PATIENT_A, PATIENT_B = 90811, 90812
PLAN_A, PLAN_B = 90821, 90822
DOCTOR = 90831


@pytest.fixture()
def tenants():
    """Two clinics with their own patient, plan and progress row."""
    from app.models.doctor_patient import DoctorPatient
    from app.models.rehab_progress import RehabProgress
    from tests.support import ensure_plan_row, ensure_referenced_rows

    create_all_sqlite_safe(engine, Base)
    db = SessionLocal()
    ensure_referenced_rows(db, clinic_id=CLINIC_A, user_id=DOCTOR, role="doctor")
    ensure_plan_row(
        db, plan_id=PLAN_A, patient_id=PATIENT_A, clinic_id=CLINIC_A,
        doctor_id=DOCTOR, diagnosis="ACL tear, left knee",
    )
    ensure_plan_row(db, plan_id=PLAN_B, patient_id=PATIENT_B, clinic_id=CLINIC_B,
                    diagnosis="other tenant")
    # Idempotent like the ensure_* helpers above: this fixture is function-scoped
    # and commits, so a bare add() made every test after the first fail on setup
    # with a UNIQUE violation — five of the six tests in this file never ran.
    if not db.query(DoctorPatient).filter_by(
        doctor_id=DOCTOR, patient_id=PATIENT_A, clinic_id=CLINIC_A
    ).first():
        db.add(DoctorPatient(doctor_id=DOCTOR, patient_id=PATIENT_A,
                             clinic_id=CLINIC_A, status="active"))
    for patient, clinic, plan in ((PATIENT_A, CLINIC_A, PLAN_A),
                                  (PATIENT_B, CLINIC_B, PLAN_B)):
        # rehab_progress has no unique key, so an unguarded add accumulates a
        # row per test and quietly changes what the search tests count.
        if not db.query(RehabProgress).filter_by(
            patient_id=patient, clinic_id=clinic, plan_id=plan
        ).first():
            db.add(RehabProgress(patient_id=patient, clinic_id=clinic, plan_id=plan,
                                 current_day=3, current_phase=1))
    db.commit()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


@pytest.fixture()
def client(tenants, monkeypatch):
    """The real router, a real session, and the flag forced on."""

    def _build(role: str = "doctor"):
        app = FastAPI()
        app.include_router(fhir_router, prefix="/api/fhir")
        user = SimpleNamespace(id=DOCTOR, role=role, clinic_id=CLINIC_A)
        app.dependency_overrides[get_db] = lambda: tenants
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_optional_current_user] = lambda: user
        app.dependency_overrides[get_current_clinic_id] = lambda: CLINIC_A
        monkeypatch.setattr("app.api.endpoints.fhir.is_enabled",
                            lambda *a, **k: True)
        return TestClient(app, raise_server_exceptions=False)

    return _build


def _body(response):
    payload = response.json()
    return payload.get("data", payload) if isinstance(payload, dict) else payload


# -- the two live faults -------------------------------------------------


def test_observation_search_by_patient_answers_instead_of_erroring(client):
    """Was 500: _verify_patient_access() missing 1 required argument."""
    r = client().get(f"/api/fhir/Observation?patient={PATIENT_A}")
    assert r.status_code == 200, r.text


def test_observation_search_has_no_unscoped_form_and_refuses_the_admin(client):
    """Was returning Patient/90812 — another clinic's patient — to an admin.
    Until 2026-09-29 the fix pinned here was clinic scoping of the admin's
    unscoped search. That search no longer exists for anyone: the system admin
    is not a clinical reader (app/api/deps/patient_access.py), and every other
    caller must name a patient it holds."""
    assert client(role="admin").get("/api/fhir/Observation").status_code == 403
    assert client(role="admin").get(f"/api/fhir/Observation?patient={PATIENT_A}").status_code == 403
    assert client(role="admin").get(f"/api/fhir/Patient/{PATIENT_A}").status_code == 403
    assert client().get("/api/fhir/Observation").status_code == 403
    r = client().get(f"/api/fhir/Observation?patient={PATIENT_A}")
    assert r.status_code == 200, r.text
    subjects = [e["resource"]["subject"]["reference"] for e in _body(r)["entry"]]
    assert subjects == [f"Patient/{PATIENT_A}"]


# -- the four R4 violations ---------------------------------------------


def test_observation_carries_no_null_components(client):
    """Was `component: [null, null]`: rehab_progress has neither pain_score
    nor compliance_rate, and both conditional expressions fell through to
    None. FHIR has no null array element."""
    r = client().get(f"/api/fhir/Observation?patient={PATIENT_A}")
    for entry in _body(r)["entry"]:
        components = entry["resource"].get("component", [])
        assert components == [c for c in components if c is not None]


def test_careplan_author_is_one_reference_not_a_list(client):
    """R4 CarePlan.author is 0..1. A list fails validation outright."""
    r = client().get(f"/api/fhir/CarePlan/{PLAN_A}")
    assert r.status_code == 200, r.text
    assert isinstance(_body(r)["author"], dict)


def test_patient_omits_an_absent_name_rather_than_sending_an_empty_one(client):
    """R4 `string` must contain a non-whitespace character, so the old
    `text: full_name or ""` produced an invalid document for any patient
    whose user row carried no name."""
    r = client().get(f"/api/fhir/Patient/{PATIENT_A}")
    assert r.status_code == 200, r.text
    for name in _body(r).get("name", []):
        assert name.get("text", "").strip()
    for telecom in _body(r).get("telecom", []):
        assert telecom.get("value")


def test_capability_statement_carries_a_date(client):
    """R4 CapabilityStatement.date is 1..1."""
    r = client().get("/api/fhir/metadata")
    assert r.status_code == 200, r.text
    assert _body(r).get("date")


class TestTheGatewayIsAReadHatch:
    """What the gateway is, stated as invariants, because "hospital
    integration" is the phrase it is filed under and it is only half of one.

    A FHIR server that hospitals write to is a different product with a
    different risk profile: an external system mutating clinical rows, an
    authorization model that is not a browser session, and a conformance
    surface an order of magnitude larger. This one reads. These tests pin
    that, so the day a write route is added it is a decision somebody made,
    not a Tuesday.
    """

    def test_every_route_is_a_read(self):
        """Enumerated from the served OpenAPI document, not from the source.

        Read from `app.openapi()` rather than `app.routes` deliberately: this
        application includes its routers lazily, so `app.routes` holds opaque
        `_IncludedRouter` objects and NO path under /api/fhir — a scan of it
        finds nothing and passes no matter what the gateway does. That vacuum
        was the first version of this test, and adding a POST route did not
        turn it red. The OpenAPI document resolves the routers and is also the
        contract a hospital's integrator would be handed.
        """
        from app.main import app as served_app

        paths = served_app.openapi()["paths"]
        served = {p: sorted(m.upper() for m in ops) for p, ops in paths.items()
                  if p.startswith("/api/fhir")}
        assert served, "the gateway serves no routes at all; this test is measuring nothing"
        writes = {p: m for p, m in served.items() if set(m) - {"GET"}}
        assert writes == {}, f"the FHIR gateway now accepts writes: {writes}"

    def test_the_gateway_is_off_until_a_clinic_turns_it_on(self):
        """The seeded default is disabled, and the flag is what gates it.

        Worth pinning because the endpoints are mounted unconditionally — the
        router is always there; only `is_enabled` stands between a fresh
        deployment and an open read surface.
        """
        from app.services.feature_flags import DEFAULT_FLAGS

        seeded = {f["name"]: f for f in DEFAULT_FLAGS}
        assert "fhir_endpoints" in seeded, "the flag that gates the gateway must exist"
        assert seeded["fhir_endpoints"]["enabled"] is False
        assert seeded["fhir_endpoints"]["rollout_percentage"] == 0.0

    def test_a_reader_still_needs_a_clinic_session(self):
        """No machine-to-machine path: every RESOURCE route takes the ordinary
        user and clinic dependencies, so an EHR cannot authenticate as itself.

        This is the concrete reason the row is not a pass — a hospital
        integration that requires a human's browser session is a report
        export, not an integration.
        """
        from app.main import app as served_app

        anonymous = TestClient(served_app)
        for path in (
            f"/api/fhir/Patient/{PATIENT_A}",
            "/api/fhir/CarePlan",
            "/api/fhir/Condition",
            "/api/fhir/Observation",
        ):
            r = anonymous.get(path)
            assert r.status_code in (401, 403), f"{path} answered {r.status_code} unauthenticated"

    def test_discovery_is_open_and_says_nothing(self):
        """`/metadata` is public on purpose — R4 expects a client to be able to
        discover a server before it authenticates — and it is careful about it.

        To a requester without the flag it returns a valid CapabilityStatement
        whose resource list is EMPTY, with documentation saying why. The failure
        this forecloses is the ordinary one for a discovery endpoint: advertising
        the resource catalogue, and therefore the deployment's shape, to anybody
        who asks.
        """
        from app.main import app as served_app

        r = TestClient(served_app).get("/api/fhir/metadata")
        assert r.status_code == 200
        body = r.json()
        assert body["resourceType"] == "CapabilityStatement"
        assert body["fhirVersion"] == "4.0.1"
        assert body["rest"][0]["resource"] == [], "an ungated requester must be told nothing"
        assert body["rest"][0].get("documentation"), "and must be told why"
