"""Rows for the doctor-Audit tests: two clinics, two doctors, named patients.

PostgreSQL only, like the other ledger tests: the ledger's NOT NULL foreign keys
are not enforced on SQLite. Rows are flushed parent-first; SQLAlchemy does not
order inserts by a bare ForeignKey.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import count

from app.core.clinic_time import CLINIC_TZ
from app.models.clinic import Clinic
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_reward_ledger import DoctorRewardLedger
from app.models.patient import Patient
from app.models.user import User

_seq = count(1)


def tashkent(month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    """A 2026 wall-clock time in the clinic's zone."""
    return datetime(2026, month, day, hour, minute, tzinfo=CLINIC_TZ)


@dataclass
class World:
    clinic: int
    other_clinic: int
    doctor: int
    other_doctor: int
    patient: int          # clinic, assigned to doctor, named "Aziz Karimov"
    second_patient: int   # clinic, assigned to doctor, named 'Karimov, "Aziz" Jr'
    unnamed_patient: int  # clinic, no linked user, so no name
    foreign_patient: int  # other_clinic, assigned to doctor there
    assignment: int       # doctor_patient.id of (doctor, patient)


def build_world(db, *, assigned_at: datetime) -> World:
    n = next(_seq)
    clinic = Clinic(name="Audit Clinic", slug=f"audit-clinic-{n}")
    other_clinic = Clinic(name="Other Clinic", slug=f"other-clinic-{n}")
    db.add_all([clinic, other_clinic])
    db.flush()
    doctor, other_doctor = User(role="doctor"), User(role="doctor")
    db.add_all([doctor, other_doctor])
    db.flush()

    def patient(clinic_id: int, name: str | None) -> Patient:
        user_id = None
        if name is not None:
            user = User(role="patient")
            user.full_name = name
            db.add(user)
            db.flush()
            user_id = user.id
        row = Patient(clinic_id=clinic_id, user_id=user_id)
        db.add(row)
        db.flush()
        return row

    p1 = patient(clinic.id, "Aziz Karimov")
    p2 = patient(clinic.id, 'Karimov, "Aziz" Jr')
    p3 = patient(clinic.id, None)
    p4 = patient(other_clinic.id, "Foreign Patient")
    assignments = [
        DoctorPatient(doctor_id=doctor.id, patient_id=p.id, clinic_id=c, status="active", assigned_at=assigned_at)
        for p, c in ((p1, clinic.id), (p2, clinic.id), (p3, clinic.id), (p4, other_clinic.id))
    ]
    db.add_all(assignments)
    db.flush()
    return World(
        clinic=clinic.id, other_clinic=other_clinic.id, doctor=doctor.id, other_doctor=other_doctor.id,
        patient=p1.id, second_patient=p2.id, unnamed_patient=p3.id, foreign_patient=p4.id,
        assignment=assignments[0].id,
    )


def ledger_row(db, world: World, *, patient: int, amount: str, at: datetime, eligibility: str = "eligible",
               currency: str = "UZS", net: str | None = "100.00", allocated: str | None = None,
               gross: str = "1000.00", event_type: str = "payment", clinic: int | None = None,
               doctor: int | None = None) -> DoctorRewardLedger:
    n = next(_seq)
    row = DoctorRewardLedger(
        clinic_id=clinic or world.clinic,
        doctor_id=doctor or world.doctor,
        patient_id=patient,
        subscription_reference=f"sub-{n}",
        subscription_period_start=at,
        subscription_period_end=at + timedelta(days=30),
        gross_subscription_amount=Decimal(gross),
        net_eligible_subscription_revenue=None if net is None else Decimal(net),
        allocated_patient_revenue=None if allocated is None else Decimal(allocated),
        currency=currency,
        reward_rate=Decimal("0.33"),
        calculated_reward_amount=Decimal(amount),
        event_type=event_type,
        eligibility_status=eligibility,
        payout_status="pending" if eligibility == "eligible" else "excluded",
        idempotency_key=f"audit-test-{n}",
        created_at=at,
    )
    db.add(row)
    db.flush()
    return row
