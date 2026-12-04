"""The check-in response never invents a care-team notice outcome.

`CheckInResponse.recommended_action` was composed by `DailyLog.get_recommended_action()`,
a model method that knows nothing about the notification the endpoint had just
dispatched and always answers `clinician_notify: False` (action "none" unless a
flare type is set). After a check-in that DID notify the care team the API told
the patient the opposite. A first correction (e2f24c14) answered from the
router's return value of the POST request; the auditor showed that state was
discarded and every later read disagreed. RC-029 (owner decision 1): the
dispatch outcome -- persisted, deduplicated, muted or failed -- is recorded on
the patient-readable review in the same transaction as the notice, and the
response is the durable projection of that record.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from tests.fixture_schema import create_tables

import app.services.notification_router as router_module
from app.api.endpoints import checkin
from app.models.daily_log import DailyLog, DailyLogReview
from app.models.doctor_patient import DoctorPatient
from app.models.message import Message
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.schemas.checkin import DailyCheckIn

CLINIC, PATIENT_ID, PATIENT_USER, PLAN_ID = 3, 4, 50, 20


class IsolatedSession(Session):
    def query(self, *entities, **kwargs):
        return super().query(*entities, **kwargs).enable_eagerloads(False)


@pytest.fixture
def db(tmp_path):
    engine = create_engine(
        "sqlite:///" + str(tmp_path / "checkin.db"), connect_args={"check_same_thread": False}
    )
    create_tables(engine, Patient, PatientEnrollmentEvent, RehabPlan, PlanExercise, DailyLog, DailyLogReview, DoctorPatient, Message)
    with IsolatedSession(engine) as session:
        session.add(Patient(id=PATIENT_ID, user_id=PATIENT_USER, clinic_id=CLINIC, primary_language="ru"))
        session.commit()
        yield session
    engine.dispose()


def add_plan(session, thresholds):
    session.add(
        RehabPlan(
            id=PLAN_ID, clinic_id=CLINIC, patient_id=PATIENT_ID, doctor_id=7, status="delivered",
            is_approved=True, is_current_version=True, diagnosis="Synthetic fixture",
            plan_text="Synthetic fixture", version_number=1.0, output_language="ru", ai_raw_response={},
        )
    )
    for index, threshold in enumerate(thresholds):
        session.add(
            PlanExercise(
                plan_id=PLAN_ID, exercise_name=f"Fixture exercise {index}",
                exercise_id=f"FIXTURE-{index}", is_active=True, stop_if_pain_exceeds=threshold,
            )
        )
    session.commit()


def submit(session, **body):
    actor = SimpleNamespace(id=PATIENT_USER, role="patient", is_active=True)
    return checkin.submit_checkin(checkin=DailyCheckIn(**body), current_user=actor, db=session, clinic_id=CLINIC)

# The router's staged results (own_transaction=False) for each outcome.
DELIVERED = {"channels_attempted": [], "channels_succeeded": [], "_pending_db_channels": ["db_notification", "coalesce_queued"], "errors": []}
DEDUPLICATED = {"channels_attempted": ["dedup_suppressed"], "channels_succeeded": [], "errors": []}
MUTED = {"channels_attempted": ["tier_disabled"], "channels_succeeded": [], "errors": []}


def _router_answers(monkeypatch, outcome):
    calls = []

    def fake_notify(session, event, **kwargs):
        calls.append(event)
        if isinstance(outcome, Exception):
            raise outcome
        return dict(outcome)

    monkeypatch.setattr(router_module, "notify", fake_notify)
    return calls


@pytest.mark.parametrize(
    "thresholds,pain",
    [((None,), 6), ((3,), 5)],  # unassessed review; above the patient's own threshold
)
@pytest.mark.parametrize(
    "outcome,notice,notified",
    [(DELIVERED, "persisted", True), (DEDUPLICATED, "deduplicated", True), (MUTED, "muted", False)],
)
def test_the_recorded_dispatch_outcome_is_the_response(db, monkeypatch, thresholds, pain, outcome, notice, notified):
    calls = _router_answers(monkeypatch, outcome)
    add_plan(db, thresholds=thresholds)

    response = submit(db, pain_score=pain, mood_score=7)

    assert len(calls) == 1
    action = response.recommended_action
    assert action["action"] == "clinician_review_required"
    assert action["clinician_notify"] is notified
    assert action["care_team_notice"] == notice
    assert action["dose_change"] == "none"


def test_a_failed_dispatch_is_not_reported_as_notified(db, monkeypatch):
    _router_answers(monkeypatch, RuntimeError("synthetic dispatch failure"))
    add_plan(db, thresholds=(None,))

    response = submit(db, pain_score=6, mood_score=7)

    assert response.recommended_action["action"] == "clinician_review_required"
    assert response.recommended_action["clinician_notify"] is False
    assert response.recommended_action["care_team_notice"] == "failed"


def test_a_routine_checkin_claims_no_notice(db, monkeypatch):
    calls = _router_answers(monkeypatch, DELIVERED)
    add_plan(db, thresholds=(5,))

    response = submit(db, pain_score=2, mood_score=7)

    assert calls == []
    assert response.recommended_action["action"] == "none"
    assert response.recommended_action["clinician_notify"] is False
