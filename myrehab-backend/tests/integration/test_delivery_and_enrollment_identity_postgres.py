"""Two concurrent requests never create a second delivery record or a second enrollment.

ISOLATED-PG, through the deployed endpoint functions, each request in its own
session and connection, as two gunicorn workers would run them.

Both writers were select-then-insert with no database identity (measured on the
deployed v1208 schema, preview and staging, 2026-10-09):

* plan_delivery._get_or_create_confirmation — POST /plans/{id}/delivery/opened
  and /acknowledge, called by the web patient plan screen. Two calls that both
  find no row both insert one; GET /plans/{id}/delivery and set-start-date then
  read whichever `.first()` returns, so a plan the patient acknowledged can be
  read as never acknowledged.
* patients.create_patient — POST /patients from the doctor's register-patient
  composer. Two submissions for one existing account in one clinic both insert
  an enrollment; the chart (plans, jobs, labs, check-ins) splits across them.

The reproduction makes the interleaving deterministic instead of hoping for it:
each request is held at its INSERT until the other has also reached its INSERT,
so both have already looked and found nothing — exactly the losing interleaving.
After the fix each writer is an atomic insert-if-absent on the database's own
unique key, so the second request finds the first one's row.
"""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import event

pytestmark = pytest.mark.skipif(
    "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
    reason="Requires isolated PostgreSQL",
)

from app.api.endpoints import patients as patients_endpoint  # noqa: E402
from app.api.endpoints import plan_delivery  # noqa: E402
from app.core.exception_handler import AppException  # noqa: E402
from app.db.database import SessionLocal  # noqa: E402
from app.models.clinic import Clinic  # noqa: E402
from app.models.doctor import Doctor  # noqa: E402
from app.models.doctor_clinic_membership import DoctorClinicMembership  # noqa: E402
from app.models.doctor_patient import DoctorPatient  # noqa: E402
from app.models.patient import Patient  # noqa: E402
from app.models.plan_delivery_confirmation import PlanDeliveryConfirmation  # noqa: E402
from app.models.rehab_plan import RehabPlan  # noqa: E402
from app.models.user import User  # noqa: E402
from app.schemas.patient import CreatePatientRequest  # noqa: E402

_CLINIC, _DOCTOR, _PATIENT_USER = 96101, 96101, 96102


@pytest.fixture
def seeded():
    with SessionLocal() as db:
        db.add(Clinic(id=_CLINIC, slug="identity-race", name="Identity race", is_active=True))
        db.add(User(id=_DOCTOR, role="doctor", is_active=True, hashed_password="test-doctor"))
        db.add(
            User(
                id=_PATIENT_USER,
                role="patient",
                is_active=True,
                hashed_password="existing-test-password",
                full_name="Synthetic Identity Race",
                phone="+998900009610",
            )
        )
        db.commit()
        db.add(Doctor(user_id=_DOCTOR, is_verified=True))
        db.add(DoctorClinicMembership(doctor_user_id=_DOCTOR, clinic_id=_CLINIC, status="active"))
        db.commit()
    yield


def _held_at_insert(table: str, parties: int):
    """Hold each request at its INSERT INTO <table> until `parties` have arrived."""
    barrier = threading.Barrier(parties)
    bind = SessionLocal().get_bind()

    def hold(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith(f"INSERT INTO {table.upper()}"):
            try:
                barrier.wait(timeout=5)
            except threading.BrokenBarrierError:
                pass

    event.listen(bind, "before_cursor_execute", hold)
    return lambda: event.remove(bind, "before_cursor_execute", hold)


def _delivered_plan_without_a_delivery_record() -> tuple[int, int]:
    """A delivered, approved plan whose delivery record does not exist yet.

    Plans delivered before plan_writer wrote the record at delivery, and plans
    moved to `delivered` by scripts/backfill_approved_to_delivered.py, are this
    shape; the patient's first open creates the record.
    """
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        patient = Patient(user_id=_PATIENT_USER, clinic_id=_CLINIC, enrollment_status="active")
        db.add(patient)
        db.flush()
        plan = RehabPlan(
            clinic_id=_CLINIC,
            patient_id=patient.id,
            doctor_id=_DOCTOR,
            diagnosis="identity race",
            status="delivered",
            is_approved=True,
            approved_at=now,
            delivered_at=now,
            is_current_version=True,
            version_number=1.0,
        )
        db.add(plan)
        db.commit()
        return plan.id, patient.id


def test_concurrent_open_and_acknowledge_keep_one_delivery_record(seeded):
    plan_id, patient_id = _delivered_plan_without_a_delivery_record()
    patient = SimpleNamespace(id=_PATIENT_USER, role="patient")
    release = _held_at_insert("plan_delivery_confirmation", 2)

    def opened():
        with SessionLocal() as db:
            return plan_delivery.mark_plan_opened(
                plan_id=plan_id, db=db, current_user=patient, clinic_id=_CLINIC
            )

    def acknowledged():
        with SessionLocal() as db:
            return plan_delivery.acknowledge_plan(
                plan_id=plan_id,
                body=plan_delivery.AcknowledgeRequest(read_duration_seconds=42),
                db=db,
                current_user=patient,
                clinic_id=_CLINIC,
            )

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [f.result(timeout=30) for f in [pool.submit(opened), pool.submit(acknowledged)]]
    finally:
        release()
    assert [r["status"] for r in results] == ["opened", "acknowledged"]

    with SessionLocal() as db:
        rows = (
            db.query(PlanDeliveryConfirmation)
            .filter(
                PlanDeliveryConfirmation.plan_id == plan_id,
                PlanDeliveryConfirmation.patient_id == patient_id,
            )
            .all()
        )
        assert len(rows) == 1, f"{len(rows)} delivery records for one plan and patient"
        assert rows[0].opened_at is not None
        assert rows[0].acknowledged_at is not None
        assert rows[0].read_time_seconds == 42
        # What the patient's screen reads back is the acknowledgement it made.
        read = plan_delivery.get_plan_delivery(
            plan_id=plan_id, db=db, current_user=patient, clinic_id=_CLINIC
        )
        assert read["acknowledged_at"] is not None


def test_two_registrations_of_one_account_keep_one_enrollment(seeded, monkeypatch):
    monkeypatch.setattr(patients_endpoint, "enqueue_sms", Mock())
    payload = CreatePatientRequest(full_name="Synthetic Identity Race", phone="+998900009610")
    doctor = SimpleNamespace(id=_DOCTOR, role="doctor")
    release = _held_at_insert("patients", 2)

    def register():
        with SessionLocal() as db:
            return patients_endpoint.create_patient(
                payload=payload, current_user=doctor, db=db, clinic_id=_CLINIC
            )

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(register), pool.submit(register)]
            results, refused = [], []
            for future in futures:
                try:
                    results.append(future.result(timeout=30))
                except AppException as exc:
                    refused.append(exc.code)
    finally:
        release()

    with SessionLocal() as db:
        enrollments = (
            db.query(Patient)
            .filter(Patient.user_id == _PATIENT_USER, Patient.clinic_id == _CLINIC)
            .all()
        )
        assert len(enrollments) == 1, f"{len(enrollments)} enrollments of one account in one clinic"
        assert {r["patient_id"] for r in results} == {enrollments[0].id}
        # S5: the second registration finds the account active here and is refused.
        assert [r["created_new_enrollment"] for r in results] == [True]
        assert refused == ["PATIENT_ALREADY_REGISTERED"]
        assignments = (
            db.query(DoctorPatient)
            .filter(DoctorPatient.clinic_id == _CLINIC, DoctorPatient.doctor_id == _DOCTOR)
            .all()
        )
        assert [a.patient_id for a in assignments] == [enrollments[0].id]
