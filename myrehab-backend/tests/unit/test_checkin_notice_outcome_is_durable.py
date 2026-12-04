"""RC-029: a check-in review's care-team notice outcome is durable, identity-based and
never muted away; the review keeps the value that triggered it.

Real router, real templates, real ORM (full schema on the test database); only the
authenticated identities and the clinic dependency are replaced. Every assertion
is a write-then-read round trip through the check-in endpoints the web Today page
and the doctor's chart use.

Before the fix (host 33e4d827 + engine b231062):
* the notice outcome was never persisted, so every read reported it unknown;
* the unassessed review was a tier-2 `symptom_submitted`, dropped entirely when
  the doctor muted tier 2, and re-sent on a 60-minute timer;
* a later lower pain report on the same day overwrote the value the review was
  caused by (auditor: PAIN_ABOVE_PLAN_STOP_THRESHOLD paired with pain_score 1);
* `/something-wrong` reported `alert_sent` from the request only.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id
from app.api.endpoints import checkin
from app.core.clinic_time import clinic_today
from app.db.database import Base, SessionLocal, engine, get_db
from app.models.clinic import Clinic
from app.models.daily_log import DailyLog
from app.models.doctor_patient import DoctorPatient
from app.models.notification import Notification, NotificationPreference
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe


@pytest.fixture(autouse=True)
def _schema():
    create_all_sqlite_safe(engine, Base)


class World:
    def __init__(self, db, client, doctor, patient, clinic):
        self.db, self.client, self.doctor, self.patient, self.clinic = db, client, doctor, patient, clinic

    def plan(self, *thresholds):
        plan = RehabPlan(
            clinic_id=self.clinic.id, patient_id=self.patient.id, doctor_id=self.doctor.id, status="delivered",
            is_approved=True, is_current_version=True, diagnosis="Synthetic fixture",
            plan_text="Synthetic fixture", version_number=1.0, output_language="ru", ai_raw_response={},
        )
        self.db.add(plan)
        self.db.commit()
        for index, threshold in enumerate(thresholds):
            self.db.add(PlanExercise(plan_id=plan.id, exercise_name=f"Fixture {index}",
                                     exercise_id=f"FIXTURE-{index}", is_active=True,
                                     stop_if_pain_exceeds=threshold))
        self.db.commit()

    def assign(self):
        self.db.add(DoctorPatient(doctor_id=self.doctor.id, patient_id=self.patient.id,
                                  clinic_id=self.clinic.id, status="active"))
        self.db.commit()

    def checkin(self, **body):
        response = self.client.post("/api/checkin/daily", json={"mood_score": 7, **body})
        assert response.status_code == 200, response.text
        return response.json()["recommended_action"]

    def reads(self, chart=True):
        responses = [self.client.get("/api/checkin/today"), self.client.get("/api/checkin/history")]
        if chart:
            responses.append(self.client.get(f"/api/checkin/patient/{self.patient.id}"))
        for response in responses:
            assert response.status_code == 200, response.text
        today, *lists = [r.json() for r in responses]
        return [today["recommended_action"], *[rows[0]["recommended_action"] for rows in lists]]

    def notices(self, event_type=None):
        """The doctor's inbox rows for this patient (of one type, or of any type)."""
        self.db.expire_all()
        query = self.db.query(Notification).filter(
            Notification.user_id == self.doctor.id, Notification.patient_id == self.patient.id,
        )
        if event_type is not None:
            query = query.filter(Notification.notification_type == event_type)
        return query.all()

    def log(self):
        self.db.expire_all()
        return self.db.query(DailyLog).filter(DailyLog.patient_id == self.patient.id,
                                              DailyLog.log_date == clinic_today()).one()


@pytest.fixture
def world():
    db = SessionLocal()
    tag = uuid4().hex[:8]
    clinic = Clinic(name="Check-in Clinic", slug=f"checkin-{tag}", city="Tashkent", is_active=True)
    db.add(clinic)
    db.commit()
    doctor = User(role="doctor", is_active=True)
    patient_user = User(role="patient", is_active=True)
    db.add_all([doctor, patient_user])
    db.commit()
    patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active",
                      primary_language="ru")
    db.add(patient)
    db.commit()
    patient_actor = SimpleNamespace(id=patient_user.id, role="patient", is_active=True)
    doctor_actor = SimpleNamespace(id=doctor.id, role="doctor", is_active=True, is_verified=True)
    app = FastAPI()
    app.include_router(checkin.router, prefix="/api/checkin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_clinic_id] = lambda: clinic.id
    for route in checkin.router.routes:
        actor = doctor_actor if route.path == "/patient/{patient_id}" else patient_actor
        for dependency in route.dependant.dependencies:
            if dependency.call not in (get_db, get_current_clinic_id):
                app.dependency_overrides[dependency.call] = lambda actor=actor: actor
    try:
        with TestClient(app) as client:
            yield World(db, client, doctor, patient, clinic)
    finally:
        db.rollback()
        db.close()


# ── 1. the outcome is durable and identical on every read ──


def test_a_persisted_notice_reads_back_as_persisted_everywhere(world):
    world.plan(None)
    world.assign()

    written = world.checkin(pain_score=6)

    assert written["care_team_notice"] == "persisted"
    assert written["clinician_notify"] is True
    assert world.reads() == [written, written, written]
    assert len(world.notices("checkin_review")) == 1


def test_without_an_assigned_doctor_the_notice_reads_back_as_not_dispatched(world):
    world.plan(None)

    written = world.checkin(pain_score=6)

    assert written["care_team_notice"] == "not_dispatched"
    assert written["clinician_notify"] is False
    # No assigned doctor, so there is no chart read; the patient's reads agree.
    assert world.reads(chart=False) == [written, written]


def test_a_failed_commit_never_reads_back_as_notified(world, monkeypatch, caplog):
    world.plan(None)
    world.assign()
    original = world.db.commit
    calls = {"n": 0}

    def failing_once():
        calls["n"] += 1
        if calls["n"] == 2:  # the review + notice commit (the first is the day's log)
            raise RuntimeError("synthetic commit failure")
        return original()

    monkeypatch.setattr(world.db, "commit", failing_once)
    written = world.checkin(pain_score=6)
    monkeypatch.setattr(world.db, "commit", original)

    assert written["care_team_notice"] == "failed"
    assert written["clinician_notify"] is False
    assert world.notices("checkin_review") == []
    assert world.reads() == [written, written, written]
    # Surfaced to operations, not swallowed.
    assert any(r.levelname == "ERROR" and "not delivered" in r.getMessage() for r in caplog.records)


def test_an_ambiguous_commit_that_landed_is_verified_by_re_reading(world, monkeypatch):
    """The server committed and the client saw a connection error: the outcome is
    decided by re-reading, so it is neither rewritten as failed nor guessed."""
    from sqlalchemy.exc import OperationalError

    world.plan(None)
    world.assign()
    original = world.db.commit
    calls = {"n": 0}

    def lands_then_errors():
        calls["n"] += 1
        original()
        if calls["n"] == 2:
            raise OperationalError("COMMIT", {}, Exception("synthetic connection reset after commit"))

    monkeypatch.setattr(world.db, "commit", lands_then_errors)
    written = world.checkin(pain_score=6)
    monkeypatch.setattr(world.db, "commit", original)

    assert written["care_team_notice"] == "persisted"
    assert written["clinician_notify"] is True
    assert len(world.notices("checkin_review")) == 1
    assert world.reads() == [written, written, written]


# ── 2. the review keeps the value that triggered it ──


def test_a_later_lower_report_never_rewrites_the_triggering_value(world):
    world.plan(3)
    world.assign()

    world.checkin(pain_score=6)
    later = world.checkin(pain_score=1)

    assert world.log().pain_score == 1
    review = later["reviews"][0]
    assert review["review_code"] == "PAIN_ABOVE_PLAN_STOP_THRESHOLD"
    assert review["trigger_pain_score"] == 6
    assert len(world.notices("patient_alert")) == 1


# ── 5. /something-wrong reports through the same projection ──


def test_a_reported_concern_reads_back_through_the_projection(world):
    world.plan(5)
    world.assign()

    reported = world.client.post("/api/checkin/something-wrong", json={"description": "Synthetic concern"})

    assert reported.status_code == 200
    assert reported.json()["alert_sent"] is True
    state = world.reads()[0]
    assert state["review_code"] == "patient_reported_concern"
    assert state["care_team_notice"] == "persisted"
    assert state["clinician_notify"] is True


def test_a_reported_concern_without_a_doctor_reads_back_as_not_sent(world):
    world.plan(5)

    reported = world.client.post("/api/checkin/something-wrong", json={"description": "Synthetic concern"})

    assert reported.json()["alert_sent"] is False
    today = world.client.get("/api/checkin/today").json()["recommended_action"]
    assert today["clinician_notify"] is False


# ── 6. owner decision 2: never muted away; identity, not time ──


def test_a_muted_doctor_still_receives_the_review(world):
    world.plan(None)
    world.assign()
    world.db.add(NotificationPreference(user_id=world.doctor.id, tier2_enabled=False))
    world.db.commit()

    written = world.checkin(pain_score=6)

    assert written["care_team_notice"] == "persisted_push_muted"
    assert written["clinician_notify"] is True
    assert len(world.notices()) == 1


def test_repeated_identical_checkins_give_one_notice(world):
    world.plan(None)
    world.assign()

    for _ in range(3):
        world.checkin(pain_score=6)

    assert len(world.notices()) == 1


def test_a_higher_report_gives_a_new_notice(world):
    world.plan(None)
    world.assign()

    world.checkin(pain_score=6)
    later = world.checkin(pain_score=8)

    assert len(world.notices()) == 2
    assert later["reviews"][0]["trigger_pain_score"] == 8


def test_a_lower_report_gives_no_notice(world):
    world.plan(None)
    world.assign()

    world.checkin(pain_score=6)
    later = world.checkin(pain_score=4)

    assert len(world.notices()) == 1
    assert later["reviews"][0]["trigger_pain_score"] == 6
