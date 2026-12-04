"""The FHIR gateway gives a patient only the plans the doctor has confirmed AND sent.

The doctor's review is the gate (owner decision 2026-10-09: no patient consent-for-AI record). Until
bdad8de6 the FHIR patient branch (app/api/endpoints/fhir.py get_fhir_careplan / search_fhir_careplans /
search_fhir_conditions) applied ownership alone, so a generated plan awaiting the doctor (`validated`)
or an approved plan not yet delivered reached the patient as CarePlan and Condition. The PostgreSQL
journey over every patient read is
tests/api/test_a_generated_plan_reaches_the_patient_only_after_the_doctor_confirms_it.py; this file is
the same invariant for the FHIR routes on SQLite, so it runs in every local and CI run. Both
directions: the unconfirmed plans are hidden from the patient, the delivered one is served, and the
treating doctor still sees all three.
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

CLINIC = 90901
PATIENT = 90911
DOCTOR = 90931
GENERATED, APPROVED, DELIVERED = 90921, 90922, 90923
DIAGNOSES = {GENERATED: "awaiting-review diagnosis", APPROVED: "approved-unsent diagnosis",
             DELIVERED: "delivered diagnosis"}


@pytest.fixture()
def db():
    from app.models.doctor_patient import DoctorPatient
    from tests.support import ensure_plan_row, ensure_referenced_rows

    create_all_sqlite_safe(engine, Base)
    session = SessionLocal()
    ensure_referenced_rows(session, clinic_id=CLINIC, user_id=DOCTOR, role="doctor")
    for plan_id, status, approved in ((GENERATED, "validated", False), (APPROVED, "approved", True),
                                      (DELIVERED, "delivered", True)):
        ensure_plan_row(session, plan_id=plan_id, patient_id=PATIENT, clinic_id=CLINIC, doctor_id=DOCTOR,
                        status=status, is_approved=approved, diagnosis=DIAGNOSES[plan_id],
                        # PostgreSQL holds one current plan per patient and clinic (uq_rehab_plans_one_current_per_patient_clinic)
                        is_current_version=(plan_id == DELIVERED))
    if not session.query(DoctorPatient).filter_by(doctor_id=DOCTOR, patient_id=PATIENT, clinic_id=CLINIC).first():
        session.add(DoctorPatient(doctor_id=DOCTOR, patient_id=PATIENT, clinic_id=CLINIC, status="active"))
    session.commit()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def client(db, monkeypatch):
    from app.models.patient import Patient

    patient_user = db.get(Patient, PATIENT).user_id

    def _build(role: str):
        app = FastAPI()
        app.include_router(fhir_router, prefix="/api/fhir")
        user = SimpleNamespace(id=patient_user if role == "patient" else DOCTOR, role=role, clinic_id=CLINIC)
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_optional_current_user] = lambda: user
        app.dependency_overrides[get_current_clinic_id] = lambda: CLINIC
        monkeypatch.setattr("app.api.endpoints.fhir.is_enabled", lambda *a, **k: True)
        return TestClient(app, raise_server_exceptions=False)

    return _build


def _entries(response) -> set[str]:
    payload = response.json()
    payload = payload.get("data", payload)
    return {e["resource"]["id"] for e in payload.get("entry", [])}


def test_the_patient_receives_only_the_delivered_plan(client):
    patient = client("patient")
    for plan_id in (GENERATED, APPROVED):
        reply = patient.get(f"/api/fhir/CarePlan/{plan_id}")
        assert reply.status_code == 404, (plan_id, reply.status_code, reply.text[:300])
        assert DIAGNOSES[plan_id] not in reply.text
    assert patient.get(f"/api/fhir/CarePlan/{DELIVERED}").status_code == 200

    plans = patient.get(f"/api/fhir/CarePlan?patient={PATIENT}")
    assert plans.status_code == 200, plans.text
    assert _entries(plans) == {str(DELIVERED)}, plans.text[:500]

    conditions = patient.get(f"/api/fhir/Condition?patient={PATIENT}")
    assert conditions.status_code == 200, conditions.text
    for plan_id in (GENERATED, APPROVED):
        assert DIAGNOSES[plan_id] not in conditions.text, conditions.text[:500]
    assert DIAGNOSES[DELIVERED] in conditions.text, conditions.text[:500]


def test_the_treating_doctor_still_sees_every_plan(client):
    doctor = client("doctor")
    for plan_id in (GENERATED, APPROVED, DELIVERED):
        assert doctor.get(f"/api/fhir/CarePlan/{plan_id}").status_code == 200, plan_id
    assert _entries(doctor.get(f"/api/fhir/CarePlan?patient={PATIENT}")) == {
        str(GENERATED), str(APPROVED), str(DELIVERED)}
