"""D6 (2026-10-24): a reading outside a range the doctor set warns every assigned doctor.

Real router, real templates, real ORM, via the `world` fixture of the check-in tests.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints import nurse_visits, patient_vitals
from app.db.database import get_db
from app.features.patient360.application.clinical_entries import record_entry
from app.models.doctor_patient import DoctorPatient
from app.models.patient_vital_sign import PatientVitalSign
from app.models.user import User
from app.services import vital_alerts
from tests.unit.test_checkin_notice_outcome_is_durable import _schema, world  # noqa: F401

EVENT = "vital_out_of_range"


@pytest.fixture
def client(world):
    app = FastAPI()
    app.include_router(patient_vitals.router, prefix="/api/patient-vitals")
    app.dependency_overrides[get_db] = lambda: world.db
    app.dependency_overrides[get_current_clinic_id] = lambda: world.clinic.id
    app.dependency_overrides[get_current_user] = lambda: world.doctor
    with TestClient(app) as c:
        yield c


def set_ranges(world, **ranges):
    record_entry(world.db, patient=world.patient, clinic_id=world.clinic.id, field="vital_ranges",
                 state="present", value=ranges, reason=None, source="clinician", recorded_by=world.doctor)
    world.db.commit()


def read(world, client, **vitals):
    response = client.post(f"/api/patient-vitals/{world.patient.id}", json=vitals)
    assert response.status_code == 201, response.text
    return response.json()


def test_no_ranges_set_nobody_is_alerted(world, client):
    world.assign()
    read(world, client, heart_rate=132)
    assert world.notices(EVENT) == []


def test_a_reading_beyond_the_high_limit_warns_the_doctor(world, client):
    world.assign()
    set_ranges(world, heart_rate={"low": 50, "high": 110})
    read(world, client, heart_rate=132)
    [notice] = world.notices(EVENT)
    assert notice.priority == "high" and notice.escalation_deadline_at is None
    assert notice.template_params["vital"] == "heart_rate"
    assert notice.template_params["value"] == "132"
    assert notice.template_params["range"] == "50–110"


def test_only_the_limit_the_doctor_set_counts(world, client):
    world.assign()
    set_ranges(world, spo2={"low": 92, "high": None})
    read(world, client, spo2=95)
    assert world.notices(EVENT) == []
    read(world, client, spo2=85)
    assert len(world.notices(EVENT)) == 1


def test_one_notice_per_vital_per_clinic_day(world, client):
    world.assign()
    set_ranges(world, heart_rate={"low": 50, "high": 110}, spo2={"low": 92, "high": None})
    read(world, client, heart_rate=132)
    read(world, client, heart_rate=140)
    assert len(world.notices(EVENT)) == 1
    read(world, client, spo2=85)
    assert len(world.notices(EVENT)) == 2


def test_every_assigned_doctor_gets_the_notice(world, client):
    world.assign()
    second = User(role="doctor", is_active=True)
    world.db.add(second)
    world.db.commit()
    world.db.add(DoctorPatient(doctor_id=second.id, patient_id=world.patient.id,
                               clinic_id=world.clinic.id, status="active"))
    world.db.commit()
    set_ranges(world, heart_rate={"low": 50, "high": 110})
    read(world, client, heart_rate=132)
    from app.models.notification import Notification

    rows = world.db.query(Notification).filter(Notification.patient_id == world.patient.id,
                                               Notification.notification_type == EVENT).all()
    assert sorted(n.user_id for n in rows) == sorted([world.doctor.id, second.id])


def test_a_nurse_visit_reading_is_evaluated(world, monkeypatch):
    world.assign()
    set_ranges(world, heart_rate={"low": 50, "high": 110})
    visit = SimpleNamespace(id=51, patient_id=world.patient.id, vitals=None, outcome=None)
    monkeypatch.setattr(nurse_visits, "_get_writable_visit", lambda *_a: visit)
    nurse_visits.record_vitals(visit_id=51, vitals=nurse_visits.VitalsInput(heart_rate=132),
                               current_user=SimpleNamespace(id=world.doctor.id, role="nurse"), db=world.db)
    assert len(world.notices(EVENT)) == 1


def test_a_failure_while_evaluating_never_fails_the_save(world, client, monkeypatch):
    world.assign()

    def boom(*_a, **_k):
        raise RuntimeError("evaluator down")

    monkeypatch.setattr(vital_alerts, "alert_out_of_range", boom)
    body = read(world, client, heart_rate=132)
    world.db.expire_all()
    assert world.db.query(PatientVitalSign).filter_by(id=body["id"]).one().heart_rate == 132


def _recording_scope(monkeypatch, calls):
    from contextlib import contextmanager

    state = {"scope": None}

    @contextmanager
    def scope(_db, recipient_id):
        state["scope"] = recipient_id
        try:
            yield
        finally:
            state["scope"] = None

    real = vital_alerts.current_ranges

    def spy(db, patient_id, clinic_id):
        calls.append(state["scope"])
        return real(db, patient_id, clinic_id)

    monkeypatch.setattr(vital_alerts, "recipient_delivery_scope", scope)
    monkeypatch.setattr(vital_alerts, "current_ranges", spy)


def test_ranges_are_read_as_an_assigned_doctor_for_rls(world, client, monkeypatch):
    # patient_clinical_entries is RLS-bound to the patient or an assigned doctor, so a nurse's
    # session sees no ranges unless the read runs in a doctor's scope.
    world.assign()
    set_ranges(world, heart_rate={"low": 50, "high": 110})
    calls: list = []
    _recording_scope(monkeypatch, calls)
    read(world, client, heart_rate=132)
    assert calls == [world.doctor.id]
    assert len(world.notices(EVENT)) == 1


def test_no_assigned_doctor_means_the_ranges_are_never_read(world, monkeypatch):
    set_ranges(world, heart_rate={"low": 50, "high": 110})
    calls: list = []
    _recording_scope(monkeypatch, calls)
    reading = SimpleNamespace(id=1, patient_id=world.patient.id, heart_rate=132)
    assert vital_alerts.alert_out_of_range(world.db, reading, world.clinic.id) == 0
    assert calls == []


def test_a_failing_clinic_lookup_on_the_nurse_path_still_stores_the_reading(world, monkeypatch):
    world.assign()
    visit = SimpleNamespace(id=52, patient_id=world.patient.id, vitals=None, outcome=None)
    monkeypatch.setattr(nurse_visits, "_get_writable_visit", lambda *_a: visit)
    real_query = world.db.query

    def query(*entities, **kw):
        if any(getattr(e, "key", None) == "clinic_id" and getattr(e.class_, "__name__", "") == "Patient"
               for e in entities):
            raise RuntimeError("db down")
        return real_query(*entities, **kw)

    monkeypatch.setattr(world.db, "query", query)
    result = nurse_visits.record_vitals(visit_id=52, vitals=nurse_visits.VitalsInput(heart_rate=132),
                                        current_user=SimpleNamespace(id=world.doctor.id, role="nurse"), db=world.db)
    monkeypatch.undo()
    assert result["message"] == "Vitals recorded"
    assert world.db.query(PatientVitalSign).filter_by(patient_id=world.patient.id).one().heart_rate == 132
