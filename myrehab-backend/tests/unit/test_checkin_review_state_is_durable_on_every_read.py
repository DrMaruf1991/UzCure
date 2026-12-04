"""A check-in's review / care-team notice state is projected from durable records,
identically on the write and on every read.

Auditor finding on e2f24c14 (Claude Opus 5.5 subagent): POST /api/checkin/daily
answered `clinician_review_required` while the very next GET /api/checkin/today
(the web Today page's read) returned `recommended_action: null`, and /history and
/patient/{id} returned none at all. The POST computed the state from the
request's router return value and discarded it; every read used the model's
invented default (`clinician_notify: False`, action "none").

Round trip through the real router serialization: write, then read through every
endpoint that returns the check-in. The only faked boundary is the notification
router's network-free return value; the legacy clinician alert is a real row.
"""

from __future__ import annotations

import ast
import pathlib
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from tests.fixture_schema import create_tables

import app.services.notification_router as router_module
from app.api.deps import get_current_clinic_id
from app.api.endpoints import checkin
from app.db.database import get_db
from app.models.daily_log import DailyLog, DailyLogReview
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.message import Message
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan

CLINIC, PATIENT_ID, PATIENT_USER, DOCTOR_USER, PLAN_ID = 3, 4, 50, 7, 20
# The router's staged result for a persisted inbox notice (own_transaction=False).
DELIVERED = {"channels_attempted": [], "channels_succeeded": [], "_pending_db_channels": ["db_notification", "coalesce_queued"], "errors": []}


class IsolatedSession(Session):
    def query(self, *entities, **kwargs):
        return super().query(*entities, **kwargs).enable_eagerloads(False)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(router_module, "notify", lambda session, event, **kw: dict(DELIVERED))
    # An SOS stages through the router directly, to prepare its pushes.
    monkeypatch.setattr(router_module.UnifiedNotificationRouter, "route_sync", lambda self, event, **kw: dict(DELIVERED))
    engine = create_engine(
        "sqlite:///" + str(tmp_path / "checkin.db"), connect_args={"check_same_thread": False}
    )
    create_tables(engine, Patient, PatientEnrollmentEvent, RehabPlan, PlanExercise, DailyLog, DailyLogReview, DoctorPatient, DoctorPatientAssignmentEvent, Message)
    with IsolatedSession(engine) as db:
        db.add(Patient(id=PATIENT_ID, user_id=PATIENT_USER, clinic_id=CLINIC, primary_language="ru"))
        db.commit()
        patient = SimpleNamespace(id=PATIENT_USER, role="patient", is_active=True)
        doctor = SimpleNamespace(id=DOCTOR_USER, role="doctor", is_active=True, is_verified=True)
        app = FastAPI()
        app.include_router(checkin.router, prefix="/api/checkin")
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_current_clinic_id] = lambda: CLINIC
        for route in checkin.router.routes:
            actor = doctor if route.path == "/patient/{patient_id}" else patient
            for dependency in route.dependant.dependencies:
                if dependency.call not in (get_db, get_current_clinic_id):
                    app.dependency_overrides[dependency.call] = lambda actor=actor: actor
        with TestClient(app) as client:
            yield db, client
    engine.dispose()


def add_plan(db, thresholds):
    assign_doctor(db)
    db.add(
        RehabPlan(
            id=PLAN_ID, clinic_id=CLINIC, patient_id=PATIENT_ID, doctor_id=DOCTOR_USER, status="delivered",
            is_approved=True, is_current_version=True, diagnosis="Synthetic fixture",
            plan_text="Synthetic fixture", version_number=1.0, output_language="ru", ai_raw_response={},
        )
    )
    for index, threshold in enumerate(thresholds):
        db.add(
            PlanExercise(
                plan_id=PLAN_ID, exercise_name=f"Fixture exercise {index}",
                exercise_id=f"FIXTURE-{index}", is_active=True, stop_if_pain_exceeds=threshold,
            )
        )
    db.commit()


def assign_doctor(db):
    db.add(DoctorPatient(id=1, doctor_id=DOCTOR_USER, patient_id=PATIENT_ID, clinic_id=CLINIC, status="active"))
    db.commit()


def every_read(client):
    today = client.get("/api/checkin/today")
    history = client.get("/api/checkin/history")
    chart = client.get(f"/api/checkin/patient/{PATIENT_ID}")
    for response in (today, history, chart):
        assert response.status_code == 200, response.text
    return [
        today.json()["recommended_action"],
        history.json()[0]["recommended_action"],
        chart.json()[0]["recommended_action"],
    ]


@pytest.mark.parametrize(
    "thresholds,body,code",
    [
        ((None,), {"pain_score": 6, "mood_score": 7}, "PLAN_STOP_THRESHOLD_UNAVAILABLE"),
        ((3,), {"pain_score": 5, "mood_score": 7}, "PAIN_ABOVE_PLAN_STOP_THRESHOLD"),
    ],
)
def test_an_escalated_checkin_reads_back_identically_everywhere(world, thresholds, body, code):
    db, client = world
    add_plan(db, thresholds)

    written = client.post("/api/checkin/daily", json=body)
    assert written.status_code == 200, written.text
    state = written.json()["recommended_action"]

    assert state["action"] == "clinician_review_required"
    assert state["review_code"] == code
    # RC-029: the notice outcome is recorded on the patient-readable review in
    # the same transaction as the notice, so it is known on every read.
    assert state["care_team_notice"] == "persisted"
    assert state["clinician_notify"] is True
    assert every_read(client) == [state, state, state]


def test_a_durable_clinician_alert_message_is_reported_on_every_read(world):
    db, client = world
    add_plan(db, (5,))

    written = client.post("/api/checkin/daily", json={"pain_score": 2, "mood_score": 7, "has_swelling": True})
    state = written.json()["recommended_action"]

    assert state["action"] == "clinician_review_required"
    assert state["clinician_notify"] is True
    assert every_read(client) == [state, state, state]


def test_a_reported_concern_message_is_reported_on_every_read(world):
    db, client = world
    add_plan(db, (5,))

    reported = client.post("/api/checkin/something-wrong", json={"description": "Synthetic fixture concern"})
    assert reported.json()["alert_sent"] is True

    reads = every_read(client)
    assert reads[0]["clinician_notify"] is True
    assert reads[0]["action"] == "clinician_review_required"
    assert reads == [reads[0]] * 3


def test_a_routine_checkin_reads_back_as_routine_everywhere(world):
    db, client = world
    add_plan(db, (5,))

    state = client.post("/api/checkin/daily", json={"pain_score": 2, "mood_score": 7}).json()["recommended_action"]

    assert state["action"] == "none"
    assert state["clinician_notify"] is False
    assert every_read(client) == [state, state, state]


def test_no_endpoint_uses_the_models_invented_default():
    """Recurrence guard: `DailyLog.get_recommended_action()` answers without any
    record of what happened, so no API code may build a response from it."""
    root = pathlib.Path(__file__).resolve().parents[2] / "app"
    callers = []
    for path in root.rglob("*.py"):
        if path.name == "daily_log.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "get_recommended_action":
                callers.append(f"{path.relative_to(root.parent)}:{node.lineno}")
    assert callers == []
