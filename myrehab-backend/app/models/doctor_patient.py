"""Temporary doctor-patient rehab assignment.

This table is the authoritative source for who is currently treating whom in a
specific clinic/rehab episode. It is intentionally temporary and should be
closed/archived when the rehab relationship ends.
"""

import sqlalchemy as sa
from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Index, CheckConstraint, text
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship, synonym
from app.db.database import Base

# The one definition of "a live assignment", reused by the partial unique index
# so the DB and every query agree.
_LIVE_ASSIGNMENT = "status = 'active' AND episode_ended_at IS NULL"


class DoctorPatient(Base):
    __tablename__ = "doctor_patient"
    __table_args__ = (
        Index("ix_doctor_patient_doctor_clinic_status", "doctor_id", "clinic_id", "status"),
        # INVARIANT: at most ONE live assignment per (doctor, patient, clinic).
        # A partial UNIQUE index over live rows only, so a closed episode plus a
        # fresh assignment for the same pair is still allowed (history), but two
        # concurrent live assignments — which /assign refuses in code — cannot be
        # written even under a race or a future bug.
        Index(
            "ux_doctor_patient_one_live_per_pair",
            "doctor_id",
            "patient_id",
            "clinic_id",
            unique=True,
            sqlite_where=text(_LIVE_ASSIGNMENT),
            postgresql_where=text(_LIVE_ASSIGNMENT),
        ),
        # INVARIANT, enforced by the DB on every write: a row can only be
        # status='active' while its episode is open (episode_ended_at IS NULL).
        # Every runtime path that ends an episode sets a terminal status in the
        # same write, so this holds by construction — the constraint makes the
        # "active + ended" inconsistency (which hid a patient from /my while
        # blocking re-assignment; reconciled in data by v1040) impossible to
        # recreate silently, from any code path, present or future. Mirrors
        # is_active_assignment below.
        CheckConstraint(
            "status <> 'active' OR episode_ended_at IS NULL",
            name="ck_doctor_patient_active_episode_open",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    # doctor_id refers to users.id of the doctor/caregiver professional identity.
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    role = Column(String, nullable=False, default="specialist")
    status = Column(String, default="active")  # active, paused, completed, transferred, inactive
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    assigned_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    episode_started_at = Column(DateTime(timezone=True), nullable=True)
    episode_ended_at = Column(DateTime(timezone=True), nullable=True)
    ended_reason = Column(String(100), nullable=True)
    assigned_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)

    # v0.5.0 new relationship
    messages = relationship(
        "Message", back_populates="doctor_patient", order_by="desc(Message.created_at)"
    )
    assignment_events = relationship(
        "DoctorPatientAssignmentEvent",
        primaryjoin="DoctorPatient.id==DoctorPatientAssignmentEvent.assignment_id",
        order_by="desc(DoctorPatientAssignmentEvent.happened_at)",
        lazy="selectin",
    )
    patient = relationship("Patient", foreign_keys=[patient_id], lazy="joined")
    doctor = relationship("User", foreign_keys=[doctor_id], lazy="joined")

    # Semantic aliases to match architecture naming without DB rename.
    doctor_user_id = synonym("doctor_id")
    patient_enrollment_id = synonym("patient_id")

    @property
    def is_active_assignment(self) -> bool:
        return self.status == "active" and self.episode_ended_at is None


def active_assignment_filter(*, doctor_id=None, patient_id=None, clinic_id=None):
    """The ONE definition of "this doctor actively treats this patient".

    Lives in the MODEL layer because every consumer needs it — endpoints, deps
    and services alike. It previously lived only inside an endpoint module, so
    each caller hand-copied the conditions, and the copies drifted:

      * `check_ownership` dropped status + episode and reported a DISCHARGED
        patient as owned (fixed 0e634ba).
      * `nurse_visits._visit_scope` filtered on `doctor_id` ALONE — no clinic,
        no status, no episode. Reproduced live on production 2026-07-27: a
        doctor whose nine assignments to patient 1 had all ended could still
        read that patient's nurse visit (name, address, notes, vitals).
      * `checkin` pending-list and `deps.patient_access` carried partial copies.

    ALL THREE CONDITIONS ARE LOAD-BEARING:
      * `clinic_id`          — without it, a doctor assigned in one clinic
                               reaches the patient in another.
      * `status == "active"` — the ordinary assignment state.
      * `episode_ended_at IS NULL` — a row whose episode has ended is NOT a live
                               assignment even when `status` was left 'active'
                               by legacy data. Discharge is exactly where access
                               must stop.

    EVERY key is optional, so one predicate serves every shape this codebase
    needs: a single-patient authorization check (all three), a "which patients do
    I actively treat" scope (doctor + clinic), and a "which doctors actively
    treat this patient" lookup (patient + clinic). The two invariant conditions
    are always applied — that is the point.
    """
    clauses = [
        DoctorPatient.status == "active",
        DoctorPatient.episode_ended_at.is_(None),
    ]
    if doctor_id is not None:
        clauses.append(DoctorPatient.doctor_id == doctor_id)
    if patient_id is not None:
        clauses.append(DoctorPatient.patient_id == patient_id)
    if clinic_id is not None:
        clauses.append(DoctorPatient.clinic_id == clinic_id)
    return sa.and_(*clauses)
