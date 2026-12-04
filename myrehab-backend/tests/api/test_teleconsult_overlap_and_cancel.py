"""Teleconsult — doctor overlap prevention + patient self-cancel.

Covers the bug fixes shipped in this batch:
- _assert_no_doctor_time_conflict rejects overlapping bookings (create + book)
- cancel_teleconsult_session_patient sets status=cancelled for pending/scheduled
  and rejects in_progress/completed/cancelled
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_teleconsult_overlap_cancel.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints.teleconsult import (
    TeleconsultBookRequest,
    TeleconsultCancelRequest,
    TeleconsultSessionCreate,
    _assert_no_doctor_time_conflict,
    book_teleconsult_session,
    cancel_teleconsult_session_patient,
    create_teleconsult_session,
)
from app.models.clinic import Clinic
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.teleconsultation import TeleconsultSession
from app.models.user import User


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    expire_on_commit=False,
)

TEST_TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
    TeleconsultSession.__table__,
]


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


def _seed():
    db = TestingSessionLocal()
    clinic = Clinic(name="C", slug="c", address="x", is_active=True)
    db.add(clinic)
    db.flush()

    doctor_user = User(role="doctor", is_active=True, phone="+998900000001", full_name="Dr D")
    patient_user = User(role="patient", is_active=True, phone="+998900000002", full_name="P P")
    db.add_all([doctor_user, patient_user])
    db.flush()

    patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active")
    db.add(patient)
    db.flush()

    db.add(
        DoctorPatient(
            clinic_id=clinic.id,
            patient_id=patient.id,
            doctor_id=doctor_user.id,
            status="active",
            role="specialist",
        )
    )
    db.commit()
    return db, clinic, doctor_user, patient_user, patient


def _seed_session(db, *, clinic, doctor_user, patient, scheduled_at, duration_minutes=30, status="scheduled"):
    session = TeleconsultSession(
        doctor_id=doctor_user.id,
        patient_id=patient.id,
        clinic_id=clinic.id,
        session_code=TeleconsultSession.generate_session_code(),
        scheduled_at=scheduled_at,
        duration_minutes=duration_minutes,
        status=status,
        platform="zoom",
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


# ──────────────────────────────────────────────────────────────────────
# Overlap helper
# ──────────────────────────────────────────────────────────────────────


def test_overlap_helper_rejects_exact_collision():
    db, clinic, doctor_user, _patient_user, patient = _seed()
    try:
        when = datetime.now(timezone.utc) + timedelta(hours=2)
        _seed_session(db, clinic=clinic, doctor_user=doctor_user, patient=patient, scheduled_at=when, duration_minutes=30)

        with pytest.raises(HTTPException) as exc:
            _assert_no_doctor_time_conflict(
                db,
                doctor_id=doctor_user.id,
                scheduled_at=when,
                duration_minutes=30,
            )
        assert exc.value.status_code == 409
    finally:
        db.close()


def test_overlap_helper_rejects_partial_overlap():
    db, clinic, doctor_user, _patient_user, patient = _seed()
    try:
        first_start = datetime.now(timezone.utc) + timedelta(hours=2)
        _seed_session(db, clinic=clinic, doctor_user=doctor_user, patient=patient, scheduled_at=first_start, duration_minutes=30)

        with pytest.raises(HTTPException):
            _assert_no_doctor_time_conflict(
                db,
                doctor_id=doctor_user.id,
                scheduled_at=first_start + timedelta(minutes=15),  # overlaps last 15 min
                duration_minutes=30,
            )
    finally:
        db.close()


def test_overlap_helper_allows_back_to_back():
    db, clinic, doctor_user, _patient_user, patient = _seed()
    try:
        first_start = datetime.now(timezone.utc) + timedelta(hours=2)
        _seed_session(db, clinic=clinic, doctor_user=doctor_user, patient=patient, scheduled_at=first_start, duration_minutes=30)

        # New session starts exactly when the first ends.
        _assert_no_doctor_time_conflict(
            db,
            doctor_id=doctor_user.id,
            scheduled_at=first_start + timedelta(minutes=30),
            duration_minutes=30,
        )
    finally:
        db.close()


def test_overlap_helper_excludes_self_session_on_update():
    db, clinic, doctor_user, _patient_user, patient = _seed()
    try:
        when = datetime.now(timezone.utc) + timedelta(hours=2)
        session = _seed_session(db, clinic=clinic, doctor_user=doctor_user, patient=patient, scheduled_at=when, duration_minutes=30)

        # When updating the session itself, exclude it from the conflict check.
        _assert_no_doctor_time_conflict(
            db,
            doctor_id=doctor_user.id,
            scheduled_at=when,
            duration_minutes=30,
            exclude_session_id=session.id,
        )
    finally:
        db.close()


def test_overlap_helper_ignores_terminal_status_sessions():
    db, clinic, doctor_user, _patient_user, patient = _seed()
    try:
        when = datetime.now(timezone.utc) + timedelta(hours=2)
        _seed_session(
            db,
            clinic=clinic,
            doctor_user=doctor_user,
            patient=patient,
            scheduled_at=when,
            duration_minutes=30,
            status="cancelled",
        )
        # Cancelled session doesn't block new booking at the same time.
        _assert_no_doctor_time_conflict(
            db,
            doctor_id=doctor_user.id,
            scheduled_at=when,
            duration_minutes=30,
        )
    finally:
        db.close()


# ──────────────────────────────────────────────────────────────────────
# Doctor create endpoint — overlap rejection on full flow
# ──────────────────────────────────────────────────────────────────────


def test_doctor_create_session_rejects_overlap():
    db, clinic, doctor_user, _patient_user, patient = _seed()
    try:
        when = datetime.now(timezone.utc) + timedelta(hours=3)
        _seed_session(db, clinic=clinic, doctor_user=doctor_user, patient=patient, scheduled_at=when, duration_minutes=30)

        current_user = SimpleNamespace(id=doctor_user.id, role="doctor")
        with pytest.raises(HTTPException) as exc:
            create_teleconsult_session(
                data=TeleconsultSessionCreate(
                    patient_id=patient.id,
                    scheduled_at=when + timedelta(minutes=10),
                    duration_minutes=30,
                ),
                db=db,
                current_user=current_user,
                clinic_id=clinic.id,
            )
        assert exc.value.status_code == 409
    finally:
        db.close()


# ──────────────────────────────────────────────────────────────────────
# Patient book endpoint — overlap rejection on full flow
# ──────────────────────────────────────────────────────────────────────


def test_patient_book_rejects_overlap():
    db, clinic, doctor_user, patient_user, patient = _seed()
    try:
        when = datetime.now(timezone.utc) + timedelta(hours=3)
        _seed_session(db, clinic=clinic, doctor_user=doctor_user, patient=patient, scheduled_at=when, duration_minutes=30)

        current_user = SimpleNamespace(id=patient_user.id, role="patient")
        with pytest.raises(HTTPException) as exc:
            book_teleconsult_session(
                data=TeleconsultBookRequest(
                    doctor_id=doctor_user.id,
                    scheduled_at=when + timedelta(minutes=5),
                    duration_minutes=30,
                ),
                db=db,
                current_user=current_user,
                clinic_id=clinic.id,
            )
        assert exc.value.status_code == 409
    finally:
        db.close()


# ──────────────────────────────────────────────────────────────────────
# Patient self-cancel endpoint
# ──────────────────────────────────────────────────────────────────────


def test_patient_can_cancel_pending_session():
    db, clinic, doctor_user, patient_user, patient = _seed()
    try:
        when = datetime.now(timezone.utc) + timedelta(hours=6)
        session = _seed_session(
            db,
            clinic=clinic,
            doctor_user=doctor_user,
            patient=patient,
            scheduled_at=when,
            status="pending",
        )

        current_user = SimpleNamespace(id=patient_user.id, role="patient")
        resp = cancel_teleconsult_session_patient(
            session_id=session.id,
            data=TeleconsultCancelRequest(reason="busy"),
            db=db,
            current_user=current_user,
            clinic_id=clinic.id,
        )
        assert resp["status"] == "cancelled"

        db.refresh(session)
        assert session.status == "cancelled"
        assert session.doctor_notes and "patient-cancel" in session.doctor_notes
    finally:
        db.close()


def test_patient_can_cancel_scheduled_session():
    db, clinic, doctor_user, patient_user, patient = _seed()
    try:
        when = datetime.now(timezone.utc) + timedelta(hours=6)
        session = _seed_session(db, clinic=clinic, doctor_user=doctor_user, patient=patient, scheduled_at=when, status="scheduled")

        current_user = SimpleNamespace(id=patient_user.id, role="patient")
        resp = cancel_teleconsult_session_patient(
            session_id=session.id,
            data=None,
            db=db,
            current_user=current_user,
            clinic_id=clinic.id,
        )
        assert resp["status"] == "cancelled"
        db.refresh(session)
        assert session.status == "cancelled"
    finally:
        db.close()


def test_patient_cannot_cancel_in_progress_session():
    db, clinic, doctor_user, patient_user, patient = _seed()
    try:
        when = datetime.now(timezone.utc) - timedelta(minutes=5)
        session = _seed_session(db, clinic=clinic, doctor_user=doctor_user, patient=patient, scheduled_at=when, status="in_progress")

        current_user = SimpleNamespace(id=patient_user.id, role="patient")
        with pytest.raises(HTTPException) as exc:
            cancel_teleconsult_session_patient(
                session_id=session.id,
                data=None,
                db=db,
                current_user=current_user,
                clinic_id=clinic.id,
            )
        assert exc.value.status_code == 409
    finally:
        db.close()


def test_patient_cannot_cancel_completed_session():
    db, clinic, doctor_user, patient_user, patient = _seed()
    try:
        when = datetime.now(timezone.utc) - timedelta(hours=1)
        session = _seed_session(db, clinic=clinic, doctor_user=doctor_user, patient=patient, scheduled_at=when, status="completed")

        current_user = SimpleNamespace(id=patient_user.id, role="patient")
        with pytest.raises(HTTPException) as exc:
            cancel_teleconsult_session_patient(
                session_id=session.id,
                data=None,
                db=db,
                current_user=current_user,
                clinic_id=clinic.id,
            )
        assert exc.value.status_code == 409
    finally:
        db.close()


def test_patient_cannot_cancel_other_patient_session():
    db, clinic, doctor_user, patient_user, patient = _seed()
    try:
        when = datetime.now(timezone.utc) + timedelta(hours=2)
        session = _seed_session(db, clinic=clinic, doctor_user=doctor_user, patient=patient, scheduled_at=when, status="pending")

        # Create another patient in the same clinic. Their cancel must 404.
        other_user = User(role="patient", is_active=True, phone="+998900000099", full_name="Other")
        db.add(other_user)
        db.flush()
        Patient(clinic_id=clinic.id, user_id=other_user.id, enrollment_status="active")
        db.commit()

        current_user = SimpleNamespace(id=other_user.id, role="patient")
        with pytest.raises(HTTPException) as exc:
            cancel_teleconsult_session_patient(
                session_id=session.id,
                data=None,
                db=db,
                current_user=current_user,
                clinic_id=clinic.id,
            )
        # Either 404 (patient profile missing for this clinic) or 404 (session not owned).
        assert exc.value.status_code in (403, 404)
    finally:
        db.close()
