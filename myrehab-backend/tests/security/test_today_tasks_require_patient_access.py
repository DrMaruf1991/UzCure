"""W8: the patient Today routes authorize the caller against the plan's patient.

`/api/plans/today`, `/api/plans/today/status` and `/api/plans/today/feedback`
(app/api/endpoints/today_tasks.py) bound a PATIENT caller to their own plan, but
every other role took the `else` branch: any plan id in the resolved clinic, with
no assignment, link, visit or territory check and no status filter. A caregiver
linked to one patient read another patient's exercises, including a DRAFT the
doctor had not confirmed, and wrote a daily log with red-flag events into that
other patient's record. The platform admin read clinical tasks although the
canonical guard refuses system administration clinical access.

The canonical owner is app/api/deps/patient_access.assert_patient_access; the
patient-side roles (patient, caregiver) see only PATIENT_VISIBLE_STATUSES, so no
generated plan reaches the patient side before the doctor delivers it.
Executed against a real database (SQLite, the tables these routes touch).
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.endpoints import today_tasks
from app.models.caregiver import CaregiverLink
from app.models.daily_log import DailyLog
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan

CLINIC = 3
DOCTOR, OTHER_DOCTOR = 9, 10
PATIENT_A_USER, PATIENT_B_USER = 501, 502
CAREGIVER_OF_B, CAREGIVER_OF_A = 601, 602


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


def _plan(db, patient, status):
    plan = RehabPlan(
        patient_id=patient.id, doctor_id=DOCTOR, clinic_id=CLINIC, diagnosis="Knee osteoarthritis",
        status=status, is_approved=status in ("delivered", "active"), is_current_version=True,
        version_number=1.0, output_language="en",
    )
    db.add(plan)
    db.flush()
    db.add(PlanExercise(plan_id=plan.id, exercise_name="Quadriceps set", exercise_id="EX-1",
                        is_active=True, frequency="daily", sets=2, reps=10, sort_order=1))
    return plan


@pytest.fixture
def world(db):
    a = Patient(user_id=PATIENT_A_USER, clinic_id=CLINIC)
    b = Patient(user_id=PATIENT_B_USER, clinic_id=CLINIC)
    db.add_all([a, b])
    db.flush()
    now = datetime.now(timezone.utc)
    db.add_all([
        CaregiverLink(patient_id=b.id, caregiver_user_id=CAREGIVER_OF_B, caregiver_name="Synthetic", is_active=True, accepted_at=now),
        CaregiverLink(patient_id=a.id, caregiver_user_id=CAREGIVER_OF_A, caregiver_name="Synthetic", is_active=True, accepted_at=now),
        DoctorPatient(doctor_id=DOCTOR, patient_id=a.id, clinic_id=CLINIC, status="active"),
    ])
    delivered = _plan(db, a, "delivered")
    draft = _plan(db, a, "draft")
    db.commit()
    return SimpleNamespace(a=a, b=b, delivered=delivered, draft=draft)


def _user(user_id, role):
    return SimpleNamespace(id=user_id, role=role, preferred_language="en", language="en")


def _refused(call):
    with pytest.raises(HTTPException) as refused:
        call()
    assert refused.value.status_code in (403, 404)


def _today(db, user, plan):
    return today_tasks.get_today_tasks(plan_id=plan.id, db=db, current_user=user, clinic_id=CLINIC)


def _status(db, user, plan):
    return today_tasks.get_today_status(plan_id=plan.id, db=db, current_user=user, clinic_id=CLINIC)


def _feedback(db, user, plan):
    return today_tasks.submit_today_feedback(
        plan_id=plan.id, feedback=today_tasks.PatientFeedback(pain_score=8, chest_discomfort=True),
        db=db, current_user=user, clinic_id=CLINIC,
    )


@pytest.mark.parametrize(
    "intruder",
    [
        _user(CAREGIVER_OF_B, "caregiver"),
        _user(OTHER_DOCTOR, "doctor"),
        _user(701, "nurse"),
        _user(801, "gp"),
        _user(901, "admin"),
    ],
    ids=lambda u: u.role,
)
def test_an_unrelated_caller_cannot_read_or_write_another_patients_today(db, world, intruder):
    _refused(lambda: _today(db, intruder, world.delivered))
    _refused(lambda: _status(db, intruder, world.delivered))
    _refused(lambda: _feedback(db, intruder, world.delivered))
    assert db.query(DailyLog).filter(DailyLog.patient_id == world.a.id).count() == 0


@pytest.mark.parametrize("caller", [_user(PATIENT_A_USER, "patient"), _user(CAREGIVER_OF_A, "caregiver")], ids=lambda u: u.role)
def test_the_patient_side_never_sees_a_plan_the_doctor_has_not_delivered(db, world, caller):
    _refused(lambda: _today(db, caller, world.draft))
    status = _status(db, caller, world.draft)
    assert status["plan_ready"] is False and status["tasks_total"] == 0


@pytest.mark.parametrize(
    "caller",
    [_user(PATIENT_A_USER, "patient"), _user(CAREGIVER_OF_A, "caregiver"), _user(DOCTOR, "doctor")],
    ids=lambda u: u.role,
)
def test_entitled_callers_keep_the_delivered_plan(db, world, caller):
    assert _today(db, caller, world.delivered).total_tasks == 1
    assert _status(db, caller, world.delivered)["plan_ready"] is True


@pytest.mark.parametrize("caller", [_user(PATIENT_A_USER, "patient"), _user(CAREGIVER_OF_A, "caregiver")], ids=lambda u: u.role)
def test_a_replaced_plan_never_answers_today_but_its_red_flag_report_is_kept(db, world, caller):
    """R2 on every READ. get_today_status kept the by-id selector after
    get_today_tasks was fixed, and a caregiver read a replaced plan's tasks by
    id. Feedback is the patient's own daily log: a red-flag report sent with a
    stale plan id is still recorded, never refused."""
    world.delivered.is_current_version = False
    current = _plan(db, world.a, "delivered")
    db.commit()
    _refused(lambda: _today(db, caller, world.delivered))
    status = _status(db, caller, world.delivered)
    assert status["plan_ready"] is False and status["tasks_total"] == 0
    answer = _feedback(db, caller, world.delivered)
    assert answer["needs_doctor_review"] is True
    log = db.query(DailyLog).filter(DailyLog.patient_id == world.a.id).one()
    assert log.alert_triggered and log.alert_type == "CHEST_DISCOMFORT"
    # Positive control: the current plan answers.
    assert _today(db, caller, current)
    assert _status(db, caller, current)["plan_ready"] is True
