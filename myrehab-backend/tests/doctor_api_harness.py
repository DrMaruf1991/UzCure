"""In-memory SQLite plus the real app, for doctor API tests that need real queries.

Lifted from tests/api/test_alert_surfaces_agree.py. The verified-doctor gate
runs for real: it reads the Doctor row the seed marks verified. Only the
session, the caller and the clinic are overridden. Import the fixtures by name:

    from tests.doctor_api_harness import client, db_session, seed_doctor  # noqa: F401
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.core.clinic_time import clinic_today
from app.db.database import get_db
from app.main import app
from app.models.certification import Certification
from app.models.clinic import Clinic
from app.models.daily_log import DailyLog
from app.models.daily_task import DailyTask
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview
from app.models.message import Message
from app.models.notification import Notification, NotificationPreference
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_vital_sign import PatientVitalSign
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from tests.fixture_schema import create_tables, drop_tables

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

TABLES = [
    Clinic.__table__,
    User.__table__,
    Doctor.__table__,
    DoctorReview.__table__,
    Patient.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
    PatientEnrollmentEvent.__table__,
    NotificationPreference.__table__,
    Notification.__table__,
    Message.__table__,
    RehabPlan.__table__,
    PlanGenerationJob.__table__,
    DailyTask.__table__,
    DailyLog.__table__,
    PatientLabResult.__table__,
    PatientVitalSign.__table__,
    Certification.__table__,
]


@pytest.fixture
def db_session():
    create_tables(engine, TABLES)
    db = TestingSession()
    try:
        yield db
    finally:
        db.close()
        drop_tables(engine, TABLES)


@pytest.fixture
def client(db_session):
    state = {"user": None, "clinic_id": None}

    def override_get_db():
        yield db_session

    def override_clinic():
        return int(state["clinic_id"] or 1)

    def override_user():
        if state["user"] is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return state["user"]

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_clinic_id] = override_clinic
    app.dependency_overrides[get_current_user] = override_user

    with TestClient(app) as test_client:

        def auth_as(user: User, *, clinic_id: int) -> None:
            state["user"] = SimpleNamespace(
                id=user.id,
                role=user.role,
                is_active=True,
                full_name=getattr(user, "full_name", None),
            )
            state["clinic_id"] = clinic_id

        yield test_client, auth_as

    app.dependency_overrides.clear()


def add_patient(db, ctx, name: str) -> Patient:
    patient_user = User(role="patient", is_active=True)
    patient_user.full_name = name
    db.add(patient_user)
    db.flush()
    patient = Patient(
        clinic_id=ctx.clinic.id,
        user_id=patient_user.id,
        enrollment_status="active",
        diagnosis="low back pain",
    )
    db.add(patient)
    db.flush()
    db.add(
        DoctorPatient(
            clinic_id=ctx.clinic.id,
            patient_id=patient.id,
            doctor_id=ctx.doctor_user.id,
            status="active",
            role="specialist",
        )
    )
    db.commit()
    ctx.patients.append(patient)
    return patient


def seed_doctor(db, *, patients: int = 1) -> SimpleNamespace:
    clinic = Clinic(name="Harness Clinic", slug="harness-clinic", city="Tashkent", is_active=True)
    db.add(clinic)
    db.commit()
    db.refresh(clinic)
    doctor_user = User(role="doctor", is_active=True)
    doctor_user.full_name = "Dr. Harness"
    db.add(doctor_user)
    db.flush()
    db.add(Doctor(user_id=doctor_user.id, is_verified=True))
    db.commit()
    ctx = SimpleNamespace(clinic=clinic, doctor_user=doctor_user, patients=[])
    for i in range(patients):
        add_patient(db, ctx, f"Patient {i:02d}")
    return ctx


def alert(db, ctx, patient, *, priority="critical", category="critical", hours_ago=1, **fields):
    """An unresolved alert to the doctor. Today reads it by `patient_id`,
    the workload queue by `template_params`; both are set."""
    row = Notification(
        user_id=ctx.doctor_user.id,
        patient_id=patient.id,
        title="Patient alert",
        body="BP 190/110",
        notification_type="patient_alert",
        category=category,
        priority=priority,
        template_params={"patient_id": patient.id},
        created_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago),
        **fields,
    )
    db.add(row)
    db.commit()
    return row


def task(db, ctx, patient, *, status="pending", days_ago=0, **fields):
    db.add(
        DailyTask(
            patient_id=patient.id,
            plan_id=1,
            plan_exercise_id=1,
            clinic_id=ctx.clinic.id,
            scheduled_date=clinic_today() - timedelta(days=days_ago),
            exercise_name="Glute bridge",
            status=status,
            **fields,
        )
    )
    db.commit()


def pain_log(db, patient, score: int, *, days_ago: int = 0):
    db.add(
        DailyLog(
            patient_id=patient.id,
            log_date=clinic_today() - timedelta(days=days_ago),
            pain_score=score,
        )
    )
    db.commit()


def vital(db, patient, *, hours_ago: float, **readings):
    db.add(
        PatientVitalSign(
            patient_id=patient.id,
            recorded_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago),
            **readings,
        )
    )
    db.commit()


def pending_plan(db, ctx, patient, *, status: str = "draft") -> RehabPlan:
    plan = RehabPlan(
        patient_id=patient.id,
        clinic_id=ctx.clinic.id,
        diagnosis="low back pain",
        diagnosis_hash="harness",
        status=status,
        is_current_version=True,
        is_approved=False,
    )
    db.add(plan)
    db.commit()
    return plan
