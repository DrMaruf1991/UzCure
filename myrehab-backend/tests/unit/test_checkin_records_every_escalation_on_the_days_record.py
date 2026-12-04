"""Every check-in escalation is recorded on the day's record the response and the
doctor's activity feed read (DailyLog.alert_triggered / alert_type).

LIVE (preview, deployed checkin.submit_checkin, synthetic in-memory data): pain 5
against the patient's own plan threshold 3 sent a critical `patient_alert`, yet the
response said `alert_triggered: false` -- the dispatch and the day's record were
decided independently. The unassessed path already records its state; the
threshold path must too, without overwriting an earlier same-day alert.
"""

from __future__ import annotations

import pytest

import app.services.notification_router as router_module
from app.core.clinic_time import clinic_today
from app.models.daily_log import DailyLog
from tests.unit.test_checkin_response_reports_the_actual_notification_outcome import (
    DELIVERED,
    PATIENT_ID,
    add_plan,
    submit,
)
from tests.unit.test_checkin_response_reports_the_actual_notification_outcome import db as _db_fixture

db = _db_fixture


@pytest.fixture(autouse=True)
def _delivered(monkeypatch):
    monkeypatch.setattr(router_module, "notify", lambda session, event, **kw: dict(DELIVERED))


def _log(session):
    session.expire_all()
    return session.query(DailyLog).filter(DailyLog.patient_id == PATIENT_ID, DailyLog.log_date == clinic_today()).one()


def test_pain_above_the_patients_own_threshold_is_on_the_days_record(db):
    add_plan(db, thresholds=(3,))

    response = submit(db, pain_score=5, mood_score=7)

    assert response.alert_triggered is True
    assert _log(db).alert_type == "PAIN_ABOVE_PLAN_STOP_THRESHOLD"


def test_an_earlier_same_day_alert_is_never_overwritten(db):
    add_plan(db, thresholds=(3,))
    db.add(DailyLog(patient_id=PATIENT_ID, log_date=clinic_today(), alert_triggered=True,
                    alert_type="patient_reported_concern", something_wrong=True))
    db.commit()

    submit(db, pain_score=5, mood_score=7)

    assert _log(db).alert_type == "patient_reported_concern"


def test_a_routine_checkin_records_no_alert(db):
    add_plan(db, thresholds=(5,))

    response = submit(db, pain_score=2, mood_score=7)

    assert response.alert_triggered in (False, None)
