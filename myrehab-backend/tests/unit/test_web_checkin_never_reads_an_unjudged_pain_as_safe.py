"""Web check-in: a pain score is judged only by the patient's OWN plan threshold.

The web patient Today page posts `/api/checkin/daily` with the patient's 0-10 pain
score (preview-frontend apps/web/src/components/uz/patient-today.tsx). The check
runs `SafetyMonitor.check_exercise_safety`, whose only threshold is the
clinician-approved `stop_if_pain_exceeds` of the patient's current plan. When
the plan records no threshold the score cannot be judged. It used to come back
`safe_to_continue: True` and nobody was told (UNKNOWN turned into SAFE, Part O2).
Now the state is explicitly UNASSESSED, the day's record carries it and the care
team receives the report for review. No threshold is invented. Synthetic data.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from tests.fixture_schema import create_tables

from app.api.endpoints import checkin
from app.core.clinic_time import clinic_today
from app.models.daily_log import DailyLog, DailyLogReview
from app.models.doctor_patient import DoctorPatient
from app.models.message import Message
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.schemas.checkin import DailyCheckIn
from app.services.safety_monitor import SafetyMonitor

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


@pytest.fixture
def notifications(monkeypatch):
    sent = []
    import app.services.notification_router as router_module

    monkeypatch.setattr(router_module, "notify", lambda db, event, **kw: sent.append((event, kw)))
    return sent


def add_plan(db, thresholds):
    db.add(
        RehabPlan(
            id=PLAN_ID,
            clinic_id=CLINIC,
            patient_id=PATIENT_ID,
            doctor_id=7,
            status="delivered",
            is_approved=True,
            is_current_version=True,
            diagnosis="Synthetic fixture",
            plan_text="Synthetic fixture",
            version_number=1.0,
            output_language="ru",
            ai_raw_response={},
        )
    )
    for index, threshold in enumerate(thresholds):
        db.add(
            PlanExercise(
                plan_id=PLAN_ID,
                exercise_name=f"Fixture exercise {index}",
                exercise_id=f"FIXTURE-{index}",
                is_active=True,
                stop_if_pain_exceeds=threshold,
            )
        )
    db.commit()


def submit(db, **body):
    actor = SimpleNamespace(id=PATIENT_USER, role="patient", is_active=True)
    return checkin.submit_checkin(checkin=DailyCheckIn(**body), current_user=actor, db=db, clinic_id=CLINIC)


def todays_log(db):
    db.expire_all()
    return db.query(DailyLog).filter(DailyLog.patient_id == PATIENT_ID, DailyLog.log_date == clinic_today()).one()


def care_team_reports(sent):
    return [(event, kw) for event, kw in sent if event in ("patient_alert", "checkin_review")]


# ── the safety monitor's own contract ──


class _Chain:
    def __init__(self, value):
        self._value = value

    def join(self, *a, **k):
        return self

    def filter(self, *a, **k):
        return self

    def scalar(self):
        return self._value


class _ThresholdDB:
    def __init__(self, threshold):
        self._threshold = threshold

    def query(self, *a, **k):
        return _Chain(self._threshold)


@pytest.mark.parametrize("pain", [0, 6, 10])
def test_a_pain_score_without_a_recorded_threshold_is_unassessed_not_safe(pain):
    result = SafetyMonitor(_ThresholdDB(None)).check_exercise_safety(1, pain, 0, "daily_checkin")

    assert result["safe_to_continue"] is None
    assert result["assessment_status"] == "UNASSESSED"
    assert result["code"] == "PLAN_STOP_THRESHOLD_UNAVAILABLE"
    assert result["escalate"] is True
    assert "clinician_review" in result["actions"]


def test_no_reported_pain_is_not_judged_at_all():
    result = SafetyMonitor(_ThresholdDB(None)).check_exercise_safety(1, None, 0, "daily_checkin")

    assert result["safe_to_continue"] is None
    assert result["assessment_status"] == "NOT_REPORTED"
    assert result["escalate"] is False


@pytest.mark.parametrize("threshold,pain,safe", [(4, 5, False), (4, 4, True), (8, 3, True)])
def test_a_recorded_threshold_still_decides_both_ways(threshold, pain, safe):
    result = SafetyMonitor(_ThresholdDB(threshold)).check_exercise_safety(1, pain, 0, "daily_checkin")

    assert result["assessment_status"] == "ASSESSED"
    assert result["safe_to_continue"] is safe
    assert result["escalate"] is (not safe)


# ── the web check-in endpoint ──


def test_web_checkin_pain_without_a_recorded_threshold_reaches_the_care_team(db, notifications):
    add_plan(db, thresholds=(None,))

    response = submit(db, pain_score=6, mood_score=7)

    reports = care_team_reports(notifications)
    assert len(reports) == 1
    assert reports[0][1]["template_params"]["pain_score"] == 6
    log = todays_log(db)
    assert log.alert_triggered is True
    assert log.alert_type == "PLAN_STOP_THRESHOLD_UNAVAILABLE"
    assert response.alert_triggered is True


def test_web_checkin_pain_above_the_patients_own_threshold_still_alerts(db, notifications):
    add_plan(db, thresholds=(3, 6))

    submit(db, pain_score=5, mood_score=7)

    assert [event for event, _ in care_team_reports(notifications)] == ["patient_alert"]


def test_web_checkin_pain_within_the_patients_own_threshold_is_routine(db, notifications):
    add_plan(db, thresholds=(3, 6))

    response = submit(db, pain_score=3, mood_score=7)

    assert care_team_reports(notifications) == []
    assert response.alert_triggered in (False, None)


def test_web_checkin_without_a_pain_score_judges_nothing(db, notifications):
    add_plan(db, thresholds=(None,))

    submit(db, mood_score=7)

    assert care_team_reports(notifications) == []
    assert todays_log(db).alert_triggered in (False, None)
