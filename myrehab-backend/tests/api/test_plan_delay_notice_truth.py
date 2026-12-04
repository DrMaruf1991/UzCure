"""A delayed plan start past the doctor's threshold sends a real care-team notice, and says what it did.

Before (2026-10-08): POST /plans/{id}/delay set ``plan.auto_alert_sent = True``
and answered ``"doctor_alerted": true`` once the plan had waited
``delay_approval_threshold_days`` -- and sent nothing at all (no notify call
anywhere on that path). The doctor-set threshold and the persisted
``auto_alert_sent`` flag show a notice was meant to be sent; the pause sibling
(``patient_self_paused``) does send one. Real router and real ORM on the shared
contract harness.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.api.endpoints import plans as plans_mod
from app.models.notification import Notification, NotificationCoalesceQueue
from app.models.rehab_plan import RehabPlan
from tests.api.test_patient_html_contracts import (
    _seed_assigned_doctor,
    _seed_patient_context,
    setup_function as _reset_tables,
)


@pytest.fixture(autouse=True)
def _fresh_tables():
    _reset_tables()


def _waiting_plan(db, clinic, patient, *, days):
    plan = RehabPlan(patient_id=patient.id, clinic_id=clinic.id, diagnosis="Recorded diagnosis",
                     status="delivered", is_current_version=True, is_approved=True,
                     delivered_at=datetime.now(timezone.utc) - timedelta(days=days),
                     delay_approval_threshold_days=7, patient_can_self_delay=True, delay_count=0)
    db.add(plan)
    db.commit()
    return plan


def _delay(db, clinic, user, plan):
    return plans_mod.delay_plan_start(
        plan_id=plan.id, req=plans_mod.DelayRequest(reason="work"),
        token_data=SimpleNamespace(id=user.id, role="patient"), db=db, clinic_id=clinic.id,
    )


def _doctor_notices(db, doctor):
    queued = db.query(NotificationCoalesceQueue).filter(
        NotificationCoalesceQueue.user_id == doctor.id,
        NotificationCoalesceQueue.event_type == "patient_plan_start_delayed").count()
    rows = db.query(Notification).filter(
        Notification.user_id == doctor.id,
        Notification.notification_type == "patient_plan_start_delayed").count()
    return queued, rows


def test_past_the_threshold_the_doctor_gets_a_notice_and_the_answer_says_inbox():
    db, clinic, user, patient = _seed_patient_context()
    try:
        doctor = _seed_assigned_doctor(db, clinic, patient)
        plan = _waiting_plan(db, clinic, patient, days=9)
        result = _delay(db, clinic, user, plan)
        assert result["care_team_notice"] == "inbox"
        assert "doctor_alerted" not in result
        first = _doctor_notices(db, doctor)
        assert first[0] == 1  # queued once for the doctor's inbox
        db.expire_all()
        assert db.get(RehabPlan, plan.id).auto_alert_sent is True
        # Sent once: a second delay does not notify again.
        again = _delay(db, clinic, user, db.get(RehabPlan, plan.id))
        assert again["care_team_notice"] is None and _doctor_notices(db, doctor) == first
    finally:
        db.close()


def test_a_notice_that_reached_nobody_is_not_recorded_as_sent():
    db, clinic, user, patient = _seed_patient_context()  # no assigned doctor
    try:
        plan = _waiting_plan(db, clinic, patient, days=9)
        result = _delay(db, clinic, user, plan)
        assert result["care_team_notice"] == "failed"
        db.expire_all()
        # Not sent, so not marked sent: the next delay tries again.
        assert db.get(RehabPlan, plan.id).auto_alert_sent is not True
    finally:
        db.close()


def test_before_the_threshold_nothing_is_sent_and_nothing_is_claimed():
    db, clinic, user, patient = _seed_patient_context()
    try:
        doctor = _seed_assigned_doctor(db, clinic, patient)
        plan = _waiting_plan(db, clinic, patient, days=2)
        result = _delay(db, clinic, user, plan)
        assert result["care_team_notice"] is None and "doctor_alerted" not in result
        assert _doctor_notices(db, doctor) == (0, 0)
    finally:
        db.close()
