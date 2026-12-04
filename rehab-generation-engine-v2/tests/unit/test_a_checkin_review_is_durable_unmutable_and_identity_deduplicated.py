"""A check-in clinician review: durable, never muted away, deduplicated by identity.

RC-029 owner decision 2 (orchestration policy, not a clinical threshold):
* a clinician-review item always exists in the doctor's inbox/worklist; a muted
  tier may change the channel (no push) but never drop the review;
* one notice per review identity -- (day record, review code, triggering value)
  decided by the review owner -- re-notified only on new information; there is
  no time window, so an unchanged review is never re-sent on a timer.

The router previously routed the unassessed check-in review as
`symptom_submitted`: tier 2, droppable by `tier2_enabled=False`
("tier_disabled"), time-window dedup of 60 minutes keyed on the day record.

Also: the day record carries its reviews with their triggering value, and the
model no longer offers an invented recommended action.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.db.database import Base, SessionLocal, engine
from app.models.clinic import Clinic
from app.models.daily_log import DailyLog
from app.models.doctor_patient import DoctorPatient
from app.models.notification import Notification, NotificationCoalesceQueue, NotificationPreference
from app.models.patient import Patient
from app.models.user import User
from app.services.notification_router import ROUTING_RULES, NotificationEvent, UnifiedNotificationRouter
from app.services.notification_templates import render
from tests.conftest_sqlite_helper import create_all_sqlite_safe


@pytest.fixture(autouse=True)
def _schema():
    create_all_sqlite_safe(engine, Base)


@pytest.fixture
def world():
    db = SessionLocal()
    tag = uuid4().hex[:8]
    clinic = Clinic(name="Review Clinic", slug=f"review-{tag}", city="Tashkent", is_active=True)
    db.add(clinic)
    db.commit()
    doctor = User(role="doctor", is_active=True)
    patient_user = User(role="patient", is_active=True)
    db.add_all([doctor, patient_user])
    db.commit()
    patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active")
    db.add(patient)
    db.commit()
    db.add(DoctorPatient(doctor_id=doctor.id, patient_id=patient.id, clinic_id=clinic.id, status="active"))
    db.commit()
    try:
        yield db, doctor, patient
    finally:
        db.rollback()
        db.close()


def _review_event(patient, identity):
    return NotificationEvent(
        event_type="checkin_review",
        patient_id=patient.id,
        template_key="checkin_review",
        template_params={"patient_id": patient.id, "patient_name": "#fixture", "review": "PLAN_STOP_THRESHOLD_UNAVAILABLE", "pain_score": 6},
        reference_type="daily_log_review",
        reference_id=1,
        dedup_ref_key=identity,
    )


def _route(db, event):
    return UnifiedNotificationRouter(db).route_sync(event)


def _inbox(db, doctor, patient):
    return (
        db.query(Notification)
        .filter(Notification.user_id == doctor.id, Notification.patient_id == patient.id,
                Notification.notification_type == "checkin_review")
        .all()
    )


def test_a_muted_tier_never_drops_the_review(world):
    db, doctor, patient = world
    db.add(NotificationPreference(user_id=doctor.id, tier2_enabled=False))
    db.commit()

    result = _route(db, _review_event(patient, f"review:{uuid4().hex}"))

    assert "tier_disabled" not in result["channels_attempted"]
    assert "push_muted" in result["channels_attempted"]
    assert len(_inbox(db, doctor, patient)) == 1
    queued = db.query(NotificationCoalesceQueue).filter(
        NotificationCoalesceQueue.user_id == doctor.id,
        NotificationCoalesceQueue.event_type == "checkin_review",
    ).count()
    assert queued == 0  # muted: no push channel


def test_an_unmuted_review_is_in_the_inbox_and_queued_for_push(world):
    db, doctor, patient = world

    result = _route(db, _review_event(patient, f"review:{uuid4().hex}"))

    assert result["errors"] == []
    assert len(_inbox(db, doctor, patient)) == 1
    assert "coalesce_queued" in result["channels_succeeded"]


def test_the_same_identity_is_one_notice_with_no_time_window(world):
    db, doctor, patient = world
    identity = f"review:{uuid4().hex}"

    first = _route(db, _review_event(patient, identity))
    second = _route(db, _review_event(patient, identity))

    assert "dedup_suppressed" not in first["channels_attempted"]
    assert "dedup_suppressed" in second["channels_attempted"]
    assert len(_inbox(db, doctor, patient)) == 1
    assert "dedup_minutes" not in ROUTING_RULES["checkin_review"]


def test_new_information_is_a_new_identity_and_a_new_notice(world):
    db, doctor, patient = world
    base = uuid4().hex

    _route(db, _review_event(patient, f"review:{base}:6"))
    _route(db, _review_event(patient, f"review:{base}:8"))

    assert len(_inbox(db, doctor, patient)) == 2


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-Cyrl"])
def test_the_review_notice_is_authored_in_every_locale(language):
    title, body = render(
        "checkin_review",
        language,
        {"patient_name": "#fixture", "review": "PLAN_STOP_THRESHOLD_UNAVAILABLE", "pain_score": 6},
    )
    assert title and body
    assert "PLAN_STOP_THRESHOLD_UNAVAILABLE" not in body
    assert "6" in body


def test_the_day_record_has_no_invented_recommended_action():
    assert not hasattr(DailyLog, "get_recommended_action")


def test_a_review_keeps_its_triggering_value_per_code():
    from app.models.daily_log import DailyLogReview

    columns = set(DailyLogReview.__table__.columns.keys())
    assert {"daily_log_id", "patient_id", "review_code", "trigger_pain_score", "triggered_at",
            "notice_status", "notice_recorded_at"} <= columns
    unique = {tuple(c.columns.keys()) for c in DailyLogReview.__table__.constraints if c.__class__.__name__ == "UniqueConstraint"}
    assert ("daily_log_id", "review_code") in unique
