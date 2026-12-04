"""A notice that fails to dispatch is never swallowed silently.

The lab alert never fired for its whole life: `patient.first_name` raised
AttributeError inside `try: ... except Exception: logger.warning(...)`, and
nothing above WARNING ever recorded it. The same shape -- `except Exception:
pass` -- sat on the feedback clinician alert and on the achievement notice.

Invariant: on a notification path the request may still succeed, but the
failure is logged at ERROR with its stack, so it is seen. The structural
ratchet (tests/independence/test_no_host_runtime_clinical_rule.py)
refuses any new swallowing broad handler and allows none on an alerting path.
"""
from __future__ import annotations

import logging
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from app.api.endpoints import feedback_processing, gamification, patient_labs
from app.db.database import SessionLocal, engine
from app.models.daily_log import DailyLog
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.patient_lab_result import PatientLabResult
from app.models.rehab_plan import RehabPlan
from tests.fixture_schema import create_tables
from tests.support import ensure_referenced_rows

_CLINIC, _DOCTOR, _PATIENT_USER, _PATIENT, _PLAN = 90820, 90821, 90822, 90823, 90824


def _wipe(s) -> None:
    for model, column in ((PatientLabResult, PatientLabResult.patient_id), (DailyLog, DailyLog.patient_id),
                          (RehabPlan, RehabPlan.patient_id), (DoctorPatient, DoctorPatient.patient_id)):
        s.query(model).filter(column == _PATIENT).delete()
    s.query(Patient).filter(Patient.id == _PATIENT).delete()
    s.commit()


@pytest.fixture
def db():
    create_tables(engine, PatientLabResult.__table__, DoctorPatient.__table__, Patient.__table__,
                  RehabPlan.__table__, DailyLog.__table__)
    s = SessionLocal()
    _wipe(s)
    ensure_referenced_rows(s, clinic_id=_CLINIC, user_id=_PATIENT_USER)
    # feedback_processing writes DailyLog without clinic_id; on PostgreSQL the column default is 1
    # (measured on preview: daily_logs.clinic_id DEFAULT 1). That mis-tenancy is a separate reported
    # defect; the clinic row exists here so this test measures only the swallowed-notice behaviour.
    ensure_referenced_rows(s, clinic_id=1)
    ensure_referenced_rows(s, user_id=_DOCTOR, role="doctor")
    s.add(Patient(id=_PATIENT, clinic_id=_CLINIC, user_id=_PATIENT_USER, enrollment_status="active"))
    s.flush()
    s.add(DoctorPatient(clinic_id=_CLINIC, patient_id=_PATIENT, doctor_id=_DOCTOR, status="active"))
    s.add(RehabPlan(id=_PLAN, clinic_id=_CLINIC, patient_id=_PATIENT, doctor_id=_DOCTOR, status="delivered",
                    is_approved=True, is_current_version=True, diagnosis="x", plan_text="x",
                    version_number=1.0, output_language="en", ai_raw_response={}))
    s.commit()
    try:
        yield s
    finally:
        s.rollback()
        _wipe(s)
        s.close()


@pytest.fixture
def router_down(monkeypatch):
    import app.services.notification_router as router
    import app.services.care_team_notice as care_team_notice

    def fail(*args, **kwargs):
        raise RuntimeError("notification router unavailable")

    # Load both owners before replacing either binding. Otherwise a first import
    # captures the fake as its original, and monkeypatch.undo() restores the fake.
    monkeypatch.setattr(router, "notify", fail)
    monkeypatch.setattr(care_team_notice, "notify", fail)


def test_router_fault_restores_a_notice_owner_imported_for_the_first_time():
    """A fault fixture must not become a later test's real router binding."""
    code = '''import importlib, sys, pytest
module = importlib.import_module('tests.api.test_a_failed_clinician_notice_is_never_silent')
router = importlib.import_module('app.services.notification_router')
real = router.notify
# Model a worker whose selected tests have not imported the notice owner yet.
sys.modules.pop('app.services.care_team_notice', None)
vars(importlib.import_module('app.services')).pop('care_team_notice', None)
patch = pytest.MonkeyPatch()
try:
    module.router_down.__wrapped__(patch)
    owner = importlib.import_module('app.services.care_team_notice')
    assert owner.notify is not real
finally:
    patch.undo()
assert router.notify is real
assert owner.notify is real, 'fault fixture leaked its injected router into the notice owner'
'''
    result = subprocess.run([sys.executable, '-c', code],
                            cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def _errors(caplog, logger_name):
    return [r for r in caplog.records
            if r.name == logger_name and r.levelno >= logging.ERROR and r.exc_info is not None]


def test_a_failed_feedback_clinician_alert_is_logged_at_error(db, router_down, caplog):
    caplog.set_level(logging.WARNING)
    result = feedback_processing.process_patient_feedback(
        feedback=feedback_processing.DailyFeedbackInput(plan_id=_PLAN, tasks_attempted=1, tasks_completed=1,
                                                        dizziness=True),
        db=db, current_user=SimpleNamespace(id=_PATIENT_USER, role="patient"), clinic_id=_CLINIC,
    )
    assert result.needs_doctor_review is True, "the request itself still succeeds"
    # Dispatch is owned by care_team_notice (one owner for every patient-initiated notice);
    # the dropped alert is an ERROR with its stack there, and the patient is not told "notified".
    from app.services import care_team_notice
    assert _errors(caplog, care_team_notice.logger.name), "a dropped clinician alert must be an ERROR"
    assert "notified" not in (result.patient_message or "").lower()


def test_a_failed_lab_alert_is_logged_at_error(db, router_down, caplog):
    caplog.set_level(logging.WARNING)
    row = patient_labs.create_lab_result(
        patient_id=_PATIENT,
        data=patient_labs.LabResultCreate(test_name="potassium", value=6.8, unit="mmol/L",
                                          reference_min=3.5, reference_max=5.1),
        current_user=SimpleNamespace(id=_DOCTOR, role="doctor"), db=db, clinic_id=_CLINIC,
    )
    assert row.is_abnormal is True
    assert _errors(caplog, patient_labs.logger.name)


def test_a_failed_achievement_notice_is_logged_at_error(db, router_down, caplog):
    caplog.set_level(logging.WARNING)
    gamification._notify_achievement(db, _PATIENT, "t", "b")
    assert _errors(caplog, gamification.logger.name)
