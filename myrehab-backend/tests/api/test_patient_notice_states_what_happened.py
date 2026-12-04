"""The patient is told what the care-team notice actually did: delivered, inbox, failed, unconfirmed.

Before (2026-10-08): a severe symptom ALWAYS produced the patient notice "Your
doctor was notified" whatever the ``symptom_submitted`` router result said, and
daily feedback ALWAYS said "your care team has been notified". Real router and
real ORM on the shared contract harness; the router's own result is replaced
only to state the two outcomes a SQLite request cannot produce for real (a
delivered push, a raising commit).
"""
import logging
from datetime import date
from types import SimpleNamespace

import pytest

from app.api.endpoints.feedback_processing import DailyFeedbackInput, process_patient_feedback
from app.api.endpoints.patient_symptoms import SymptomLogCreate, log_symptom
from app.models.notification import Notification, NotificationCoalesceQueue
from app.models.rehab_plan import RehabPlan
from app.services import care_team_notice
from tests.api.test_patient_html_contracts import (
    _seed_assigned_doctor,
    _seed_patient_context,
    setup_function as _reset_tables,
)

OLD_CLAIM = "Your doctor was notified"


@pytest.fixture(autouse=True)
def _fresh_tables():
    _reset_tables()


def _severe(db, clinic, user):
    log_symptom(
        symptom=SymptomLogCreate.model_validate(
            {"symptom_type": "swelling", "severity": "severe", "description": "synthetic report"}
        ),
        current_user=SimpleNamespace(id=user.id, role="patient", full_name=user.full_name),
        db=db,
        clinic_id=clinic.id,
    )
    return db.query(Notification).filter(
        Notification.user_id == user.id, Notification.notification_type == "severe_symptom_alert"
    ).one()


def test_persisted_notice_tells_the_patient_it_is_in_the_care_teams_inbox():
    db, clinic, user, patient = _seed_patient_context()
    try:
        doctor = _seed_assigned_doctor(db, clinic, patient)
        ack = _severe(db, clinic, user)
        assert ack.template_key == "care_team_notice_inbox"
        assert "care team's inbox" in ack.body and OLD_CLAIM not in ack.body
        # ... and it is: the doctor's tier-2 notice is queued for the inbox.
        assert db.query(NotificationCoalesceQueue).filter(
            NotificationCoalesceQueue.user_id == doctor.id,
            NotificationCoalesceQueue.event_type == "symptom_submitted").count() == 1
    finally:
        db.close()


def test_failed_notice_says_the_care_team_could_not_be_reached_and_is_logged(caplog):
    db, clinic, user, _ = _seed_patient_context()  # no assigned doctor: nobody to reach
    try:
        with caplog.at_level(logging.ERROR, logger="app.services.care_team_notice"):
            ack = _severe(db, clinic, user)
        assert ack.template_key == "care_team_notice_failed"
        assert "could not reach your care team" in ack.body and OLD_CLAIM not in ack.body
        assert any("NOT SENT" in r.getMessage() and "symptom_submitted" in r.getMessage()
                   for r in caplog.records if r.levelno == logging.ERROR)
    finally:
        db.close()


def test_delivered_notice_says_the_care_team_was_notified(monkeypatch):
    db, clinic, user, patient = _seed_patient_context()
    try:
        _seed_assigned_doctor(db, clinic, patient)
        monkeypatch.setattr(care_team_notice, "notify", lambda *a, **k: {
            "channels_attempted": [], "channels_succeeded": ["db_notification", "push"], "errors": []})
        ack = _severe(db, clinic, user)
        assert ack.template_key == "care_team_notice_delivered"
        assert ack.body == "Your care team was notified about your report."
    finally:
        db.close()


def test_an_ambiguous_commit_is_never_reported_as_sent_or_as_failed(monkeypatch, caplog):
    db, clinic, user, patient = _seed_patient_context()
    try:
        _seed_assigned_doctor(db, clinic, patient)

        def raising(*args, **kwargs):
            raise ConnectionError("commit outcome unknown")

        monkeypatch.setattr(care_team_notice, "notify", raising)
        with caplog.at_level(logging.ERROR, logger="app.services.care_team_notice"):
            ack = _severe(db, clinic, user)
        assert ack.template_key == "care_team_notice_unconfirmed"
        assert "could not confirm" in ack.body
        assert any("UNCONFIRMED" in r.getMessage() for r in caplog.records)
    finally:
        db.close()


def _feedback(db, clinic, user, patient):
    plan = RehabPlan(patient_id=patient.id, clinic_id=clinic.id, diagnosis="Recorded diagnosis",
                     status="active", is_current_version=True, is_approved=True)
    db.add(plan)
    db.commit()
    return process_patient_feedback(
        feedback=DailyFeedbackInput(plan_id=plan.id, session_date=date.today().isoformat(),
                                    tasks_attempted=1, tasks_completed=1, dizziness=True),
        db=db,
        current_user=SimpleNamespace(id=user.id, role="patient"),
        clinic_id=clinic.id,
    )


def test_feedback_message_follows_the_notice_outcome_inbox():
    db, clinic, user, patient = _seed_patient_context()
    try:
        _seed_assigned_doctor(db, clinic, patient)
        result = _feedback(db, clinic, user, patient)
        assert result.needs_doctor_review
        assert result.patient_message.endswith("Your report was sent to your care team's inbox.")
        assert "has been notified" not in result.patient_message
    finally:
        db.close()


def test_feedback_message_follows_the_notice_outcome_failed():
    db, clinic, user, patient = _seed_patient_context()  # no assigned doctor
    try:
        result = _feedback(db, clinic, user, patient)
        assert result.patient_message.endswith("Your report was saved, but we could not reach your care team.")
    finally:
        db.close()


@pytest.mark.parametrize("result, state", [
    ({"channels_succeeded": ["db_notification", "push"], "errors": []}, "delivered"),
    ({"channels_succeeded": ["coalesce_queued"], "errors": []}, "inbox"),
    ({"channels_succeeded": [], "channels_attempted": ["dedup_suppressed"], "errors": []}, "inbox"),
    ({"channels_succeeded": [], "errors": ["router_sync: new row violates row-level security"]}, "failed"),
    ({"channels_succeeded": [], "channels_attempted": ["tier_disabled"], "errors": []}, "failed"),
    ({"channels_succeeded": ["caregiver"], "errors": []}, "failed"),
    ({"channels_succeeded": [], "errors": []}, "failed"),
    (None, "failed"),
    # Staged but never committed (own_transaction=False): not in anyone's inbox yet.
    ({"channels_succeeded": [], "_pending_db_channels": ["db_notification"], "errors": []}, "failed"),
])
def test_the_one_classification(result, state):
    assert care_team_notice.classify(result).state == state
