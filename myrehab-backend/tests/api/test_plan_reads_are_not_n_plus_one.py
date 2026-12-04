"""The plan reads issue the same number of SQL statements for 1 item as for 12.

HERMETIC (SQLite, ORM-built schema). The job list and job poll already hold
their own statement counts (tests/features/plan_generation/api/
test_job_list_pagination.py, test_poll_is_cheap.py). These are the other web
plan reads: the patient's plan (/plans/my/current, /plans/my) and the doctor's
list of a patient's plans (/plans/patient/{id}). A per-item query (lazy load,
per-exercise media lookup, per-plan version check) shows up as a count that
grows with the number of exercises or plans.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api.endpoints import plans
from app.models.clinic import Clinic
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from app.db.database import Base
from app.models.exercise_library import ExerciseLibrary
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from tests.fixture_schema import create_tables

_CLINIC, _DOCTOR, _PATIENT_USER = 1, 10, 20


def _world(exercises: int, plan_count: int):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_all_sqlite_safe(engine, Base)
    create_tables(engine, ExerciseLibrary)  # JSONB columns: the portable SQLite copy
    db = sessionmaker(bind=engine)()
    db.add(Clinic(id=_CLINIC, slug="n1", name="N+1", is_active=True))
    db.add_all([
        User(id=_DOCTOR, role="doctor", is_active=True, hashed_password="x"),
        User(id=_PATIENT_USER, role="patient", is_active=True, hashed_password="x"),
    ])
    db.flush()
    patient = Patient(user_id=_PATIENT_USER, clinic_id=_CLINIC, enrollment_status="active")
    db.add(patient)
    db.flush()
    db.add(DoctorPatient(doctor_id=_DOCTOR, patient_id=patient.id, clinic_id=_CLINIC,
                         role="primary", status="active"))
    now = datetime.now(timezone.utc)
    for number in range(plan_count):
        current = number == plan_count - 1
        plan = RehabPlan(
            clinic_id=_CLINIC, patient_id=patient.id, doctor_id=_DOCTOR, diagnosis="n1",
            status="delivered" if current else "expired", is_approved=True, approved_at=now,
            delivered_at=now, is_current_version=current, version_number=float(number + 1),
            current_phase_number=1, total_phases=1,
        )
        db.add(plan)
        db.flush()
        for index in range(exercises):
            db.add(PlanExercise(
                plan_id=plan.id, clinic_id=_CLINIC, phase_number=1, exercise_id=f"EX_{index}",
                exercise_name=f"Exercise {index}", sets=2, reps=8, frequency="daily",
                video_url=f"https://example.invalid/{index}.mp4", is_active=True, sort_order=index,
            ))
    db.commit()
    return engine, db, patient.id


def _count(engine, call) -> int:
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        call()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return len(seen)


def _reads(engine, db, patient_id):
    patient = SimpleNamespace(id=_PATIENT_USER, role="patient")
    doctor = SimpleNamespace(id=_DOCTOR, role="doctor")
    return {
        "my_current": _count(engine, lambda: plans.get_current_patient_plan(
            token_data=patient, db=db, clinic_id=_CLINIC, plan_id=None)),
        "my_list": _count(engine, lambda: plans.get_my_rehab_plans(
            token_data=patient, db=db, clinic_id=_CLINIC)),
        "doctor_patient_plans": _count(engine, lambda: plans.get_patient_plans_for_doctor(
            patient_id=patient_id, current_user=doctor, db=db, clinic_id=_CLINIC)),
    }


@pytest.mark.parametrize("dimension", ["exercises", "plans"])
def test_plan_reads_cost_the_same_for_one_item_and_twelve(dimension):
    small = _world(exercises=1, plan_count=1) if dimension == "exercises" else _world(1, 1)
    large = _world(exercises=12, plan_count=1) if dimension == "exercises" else _world(1, 12)
    one, twelve = _reads(*small), _reads(*large)
    assert all(count > 0 for count in one.values()), one
    assert twelve == one, f"statements grow with {dimension}: 1 -> {one}, 12 -> {twelve}"
