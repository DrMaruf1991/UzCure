"""Patient 360 API (directive 2026-10-18 §4, §5): statements, history, timeline, series, over HTTP.

The real router mounted as the host mounts it (``/api/plans``), the production dependencies
overridden only for identity, and a SQLite schema built from the real models. Red before the
router existed (404 on every path); green once ``app.features.patient360.api`` serves it.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.db.database import Base, get_db
from app.models.audit_log import AuditLog
from app.models.clinic import Clinic
from app.models.daily_log import DailyLog
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.patient_vital_sign import PatientVitalSign
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe


@pytest.fixture
def world(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_all_sqlite_safe(engine, Base)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        clinic = Clinic(name="C", slug=f"c-{uuid4().hex[:6]}", city="Tashkent", is_active=True)
        db.add(clinic); db.commit()
        doctor = User(role="doctor", is_active=True, full_name="Dr A")
        stranger = User(role="doctor", is_active=True, full_name="Dr B")
        puser = User(role="patient", is_active=True, full_name="Pat")
        db.add_all([doctor, stranger, puser]); db.commit()
        patient = Patient(clinic_id=clinic.id, user_id=puser.id, enrollment_status="active")
        db.add(patient); db.commit()
        db.add(DoctorPatient(clinic_id=clinic.id, patient_id=patient.id, doctor_id=doctor.id, status="active", role="specialist"))
        now = datetime.now(timezone.utc)
        db.add_all([
            PatientVitalSign(patient_id=patient.id, recorded_by=doctor.id, systolic_bp=150, diastolic_bp=92, heart_rate=88, recorded_at=now - timedelta(days=2)),
            PatientVitalSign(patient_id=patient.id, recorded_by=puser.id, systolic_bp=138, diastolic_bp=85, spo2=96, recorded_at=now - timedelta(days=1)),
            DailyLog(patient_id=patient.id, clinic_id=clinic.id, log_date=date.today() - timedelta(days=1), pain_score=4),
        ])
        db.commit()
        ids = SimpleNamespace(clinic=clinic.id, doctor=doctor.id, stranger=stranger.id, patient=patient.id)

    from app.features.plan_generation.api.routes import router

    def _db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    who = {"id": ids.doctor}
    app = FastAPI()
    app.include_router(router, prefix="/api/plans")
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(id=who["id"], role="doctor", full_name="x")
    app.dependency_overrides[get_current_clinic_id] = lambda: ids.clinic
    return TestClient(app), factory, ids, who


def test_a_statement_is_recorded_versioned_attributed_and_audited(world):
    client, factory, ids, _who = world
    base = f"/api/plans/patient360/{ids.patient}"
    r = client.put(f"{base}/record/social_history", json={"state": "present", "value": {"text": "Lives alone, 3rd floor, no lift"}, "source": "patient_reported"})
    assert r.status_code == 200, r.text
    first = r.json()
    assert (first["version"], first["state"], first["source"], first["recorded_by_name"]) == (1, "present", "patient_reported", "Dr A")

    # a stale editor is refused (optimistic concurrency), the current one supersedes
    assert client.put(f"{base}/record/social_history", json={"state": "not_assessed"}).status_code == 409
    r = client.put(f"{base}/record/social_history", json={"state": "present", "value": {"text": "Lives with daughter since 2026-10-01"}, "expected_version": 1})
    assert r.status_code == 200 and r.json()["version"] == 2

    hist = client.get(f"{base}/record/social_history/history").json()
    assert [h["version"] for h in hist] == [2, 1] and [h["is_current"] for h in hist] == [True, False]

    # rules of the vocabulary hold over HTTP
    bad = client.put(f"{base}/record/nutrition", json={"state": "not_applicable", "reason": " "})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "reason_required"
    assert client.put(f"{base}/record/no_such_field", json={"state": "not_assessed"}).status_code == 422

    with factory() as db:
        events = [a.event_type for a in db.query(AuditLog).order_by(AuditLog.id).all()]
    assert events.count("patient360.record.write") == 2 and "phi.read.patient360_record_history" in events


def test_an_unassigned_doctor_is_refused_everywhere(world):
    client, _f, ids, who = world
    who["id"] = ids.stranger
    base = f"/api/plans/patient360/{ids.patient}"
    for method, path, body in (("put", f"{base}/record/social_history", {"state": "not_assessed"}),
                               ("get", f"{base}/record/social_history/history", None),
                               ("get", f"{base}/timeline", None), ("get", f"{base}/series", None)):
        r = getattr(client, method)(path, **({"json": body} if body else {}))
        assert r.status_code == 403, (path, r.status_code)


def test_the_timeline_and_series_carry_only_recorded_measurements(world):
    client, _f, ids, _who = world
    base = f"/api/plans/patient360/{ids.patient}"
    client.put(f"{base}/record/precautions", json={"state": "present", "value": {"text": "No resisted hip flexion until week 6"}})
    tl = client.get(f"{base}/timeline").json()
    kinds = [e["kind"] for e in tl["events"]]
    assert "vital_signs" in kinds and "symptom_entry" in kinds and "clinical_entry" in kinds
    assert all(e["at"] for e in tl["events"]) and tl["events"] == sorted(tl["events"], key=lambda e: e["at"], reverse=True)
    page = client.get(f"{base}/timeline", params={"limit": 1}).json()
    assert len(page["events"]) == 1 and page["next_before"]
    rest = client.get(f"{base}/timeline", params={"before": page["next_before"], "limit": 50}).json()
    assert page["events"][0] not in rest["events"]

    series = client.get(f"{base}/series").json()
    by = {s["parameter"]: s for s in series["vitals"]}
    assert [p["value"] for p in by["systolic_bp"]["points"]] == [150.0, 138.0] and by["systolic_bp"]["unit"] == "mmHg"
    assert [p["value"] for p in by["spo2"]["points"]] == [96.0]          # one reading is one point, nothing filled in
    assert "temperature" not in by                                          # an unmeasured parameter has no series
    assert series["pain"]["points"][0]["value"] == 4.0
    assert series["adherence"] == [] and series["outcomes"] == []           # nothing recorded, nothing drawn
