#!/usr/bin/env python3
"""Create or update a patient and enroll them into a clinic.

Required env:
  DATABASE_URL
  PATIENT_FULL_NAME
  PATIENT_PHONE=+998901234567

Optional env:
  PATIENT_DIAGNOSIS=...
  CLINIC_ID=1
  ASSIGN_DOCTOR_ID=123
"""
from __future__ import annotations

import os
import sys

from sqlalchemy.orm import sessionmaker

from _shared import get_engine, setup_environment
from app.core.encryption import hash_field
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.user import User


def _normalize_uz_phone(raw_phone: str) -> str:
    digits = "".join(ch for ch in raw_phone if ch.isdigit())
    if len(digits) == 9:
        digits = "998" + digits
    if len(digits) != 12 or not digits.startswith("998"):
        raise ValueError("PATIENT_PHONE must be Uzbek format (+998XXXXXXXXX)")
    return "+" + digits


def _die(msg: str) -> None:
    print(f"ERROR: {msg}")
    sys.exit(1)


def main() -> None:
    setup_environment()

    full_name = (os.environ.get("PATIENT_FULL_NAME") or "").strip()
    phone_raw = (os.environ.get("PATIENT_PHONE") or "").strip()
    diagnosis = (os.environ.get("PATIENT_DIAGNOSIS") or "").strip() or None
    clinic_id_raw = os.environ.get("CLINIC_ID", "1")
    assign_doctor_id_raw = (os.environ.get("ASSIGN_DOCTOR_ID") or "").strip()

    if not full_name:
        _die("PATIENT_FULL_NAME is required")
    if not phone_raw:
        _die("PATIENT_PHONE is required")

    try:
        clinic_id = int(clinic_id_raw)
    except ValueError:
        _die("CLINIC_ID must be integer")
    if clinic_id < 1:
        _die("CLINIC_ID must be >= 1")

    assign_doctor_id = None
    if assign_doctor_id_raw:
        try:
            assign_doctor_id = int(assign_doctor_id_raw)
        except ValueError:
            _die("ASSIGN_DOCTOR_ID must be integer")

    normalized_phone = _normalize_uz_phone(phone_raw)
    engine = get_engine()
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = SessionLocal()
    try:
        user = (
            db.query(User)
            .filter(User.phone_hash == hash_field(normalized_phone))
            .first()
        )
        created_user = False
        if user and user.role != "patient":
            _die("Provided contact belongs to a non-patient user")

        if not user:
            user = User(
                phone=normalized_phone,
                full_name=full_name,
                role="patient",
                hashed_password="!PENDING_REGISTRATION",
                is_active=True,
                phone_verified=False,
            )
            db.add(user)
            db.flush()
            created_user = True

        patient = db.query(Patient).filter(
            Patient.user_id == user.id,
            Patient.clinic_id == clinic_id,
        ).first()
        created_patient = False
        if not patient:
            # name/phone are identity PHI on the User row, not on Patient.
            patient = Patient(
                user_id=user.id,
                clinic_id=clinic_id,
                enrollment_status="active",
                diagnosis=diagnosis,
            )
            db.add(patient)
            db.flush()
            created_patient = True
        else:
            patient.enrollment_status = "active"
            if diagnosis is not None:
                patient.diagnosis = diagnosis

        created_assignment = False
        if assign_doctor_id is not None:
            assignment = db.query(DoctorPatient).filter(
                DoctorPatient.clinic_id == clinic_id,
                DoctorPatient.patient_id == patient.id,
                DoctorPatient.doctor_id == assign_doctor_id,
                DoctorPatient.status == "active",
            ).first()
            if not assignment:
                db.add(
                    DoctorPatient(
                        clinic_id=clinic_id,
                        patient_id=patient.id,
                        doctor_id=assign_doctor_id,
                        role="primary",
                    )
                )
                created_assignment = True

        db.commit()
        print(
            "OK patient_id={patient_id} user_id={user_id} "
            "created_user={created_user} created_enrollment={created_patient} "
            "created_assignment={created_assignment}".format(
                patient_id=patient.id,
                user_id=user.id,
                created_user=created_user,
                created_patient=created_patient,
                created_assignment=created_assignment,
            )
        )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
