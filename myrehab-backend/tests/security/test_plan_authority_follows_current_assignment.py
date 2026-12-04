"""W8: who may approve, edit or steer a plan is decided by the CURRENT assignment.

The engine settled this for every generation job route (A-ISO-1, routes.require_job_access:
"A job records who generated it; it cannot say whether that doctor still treats the
patient"). The host plan routes kept authorship as authority:

- plan_approval.verify_plan_access (validate / approve / reject / new version / activate)
  admitted `plan.doctor_id == user` OR an active assignment;
- plan_exercises.verify_doctor_access (exercise edits, manual-draft field patches) did the same;
- patient_dashboard visibility / lock / unlock and plans doctor-config admitted the author ONLY.

So a doctor whose assignment had ENDED (transfer, discharge) could still approve a pending
draft for that patient, while the doctor who now treats the patient could not lock the
patient's progression for a safety review. Executed against a real database (SQLite).
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.endpoints import patient_dashboard, plan_approval, plan_exercises, plans
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan

CLINIC = 3
AUTHOR, CURRENT = 9, 10


@pytest.fixture
def db():
    import app.models  # noqa: F401
    from app.db.database import Base
    from tests.conftest_sqlite_helper import create_all_sqlite_safe

    engine = create_engine("sqlite://")
    create_all_sqlite_safe(engine, Base)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def plan(db):
    patient = Patient(user_id=501, clinic_id=CLINIC)
    db.add(patient)
    db.flush()
    ended = datetime(2026, 9, 1, tzinfo=timezone.utc)
    db.add_all([
        # The author treated the patient; that episode has ended (transfer).
        DoctorPatient(doctor_id=AUTHOR, patient_id=patient.id, clinic_id=CLINIC, status="inactive",
                      episode_ended_at=ended),
        DoctorPatient(doctor_id=CURRENT, patient_id=patient.id, clinic_id=CLINIC, status="active"),
    ])
    row = RehabPlan(
        patient_id=patient.id, doctor_id=AUTHOR, clinic_id=CLINIC, diagnosis="Knee osteoarthritis",
        status="validated", is_approved=False, is_current_version=True, version_number=1.0,
        output_language="en",
    )
    db.add(row)
    db.commit()
    return row


def _doctor(user_id):
    return SimpleNamespace(id=user_id, role="doctor")


def _refused(call):
    with pytest.raises(HTTPException) as refused:
        call()
    assert refused.value.status_code in (403, 404)


def test_the_former_author_cannot_approve_or_edit(db, plan):
    _refused(lambda: plan_approval.verify_plan_access(db, AUTHOR, "doctor", plan, CLINIC))
    _refused(lambda: plan_exercises.verify_doctor_access(db, _doctor(AUTHOR), plan.id, CLINIC))


def test_the_former_author_cannot_steer_visibility_or_start(db, plan):
    _refused(lambda: patient_dashboard.update_visibility_config(
        plan_id=plan.id, req=patient_dashboard.VisibilityConfigRequest(preview_days=3),
        token_data=_doctor(AUTHOR), db=db, clinic_id=CLINIC))
    _refused(lambda: patient_dashboard.doctor_lock_progression(
        plan_id=plan.id, token_data=_doctor(AUTHOR), db=db, clinic_id=CLINIC))
    _refused(lambda: plans.update_doctor_start_config(
        plan_id=plan.id, req=plans.DoctorStartConfigRequest(), token_data=_doctor(AUTHOR), db=db,
        clinic_id=CLINIC))


def test_the_doctor_who_treats_the_patient_now_holds_the_plan(db, plan):
    assert plan_approval.verify_plan_access(db, CURRENT, "doctor", plan, CLINIC) is True
    assert plan_exercises.verify_doctor_access(db, _doctor(CURRENT), plan.id, CLINIC).id == plan.id
    result = patient_dashboard.update_visibility_config(
        plan_id=plan.id, req=patient_dashboard.VisibilityConfigRequest(preview_days=3),
        token_data=_doctor(CURRENT), db=db, clinic_id=CLINIC)
    assert result["status"] == "success"
    assert patient_dashboard.doctor_lock_progression(
        plan_id=plan.id, token_data=_doctor(CURRENT), db=db, clinic_id=CLINIC)["status"] == "success"
    assert patient_dashboard.doctor_unlock_progression(
        plan_id=plan.id, token_data=_doctor(CURRENT), db=db, clinic_id=CLINIC)["status"] == "success"
    plans.update_doctor_start_config(
        plan_id=plan.id, req=plans.DoctorStartConfigRequest(), token_data=_doctor(CURRENT), db=db,
        clinic_id=CLINIC)
