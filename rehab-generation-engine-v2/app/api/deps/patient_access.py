"""Canonical per-patient access guard (tenant isolation + ownership).

Single source of truth for the question "may this authenticated user read/write
this patient's data?". Apply it to every endpoint that accepts a client-supplied
``patient_id`` so the check can never be silently omitted again.

Role matrix:
  - admin (system admin) -> DENIED. System administration is not clinical
                           access; accounts, clinics, enrollment state and
                           audit live at /api/admin/* and need no chart read.
  - clinic_admin        -> any patient enrolled in the resolved clinic
  - patient             -> only their own patient record
  - doctor              -> an active DoctorPatient assignment in the resolved clinic
  - nurse               -> a NurseVisit assigned to them, OR an active
                           territorial assignment held by their organisation
  - gp                  -> an active territorial assignment held by their
                           organisation (family doctor, community continuity)
  - caregiver           -> an active CaregiverLink to the patient
  - anything else       -> denied

This is the APPLICATION-LAYER control and is the primary tenant boundary today
(the database RLS backstop is enabled but inert until ``app.clinic_id`` is wired
per-transaction). Keeping the logic here — not duplicated per endpoint — is what
prevents the "fragmented tenancy" gaps where some handlers forgot the check.

The function is intentionally dependency-free (models only) so it is cheap to
unit-test in isolation. The FastAPI wrapper lives in ``app.api.deps``
(``require_patient_access``).
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps.territorial_access import has_territorial_access
from app.models.caregiver import CaregiverLink, granted_caregiver_link_filter
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.nurse_visit import NurseVisit
from app.models.patient import Patient
from app.models.user import User


def _denied() -> HTTPException:
    # 404-style message would also be defensible (avoid confirming existence),
    # but the codebase's existing guards use 403 for "not yours", so match them.
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: you do not have access to this patient",
    )


SYSTEM_ADMIN_CLINICAL_DENIED_DETAIL = (
    "Access denied: system administration does not include clinical access to patient records"
)


def system_admin_clinical_denied() -> HTTPException:
    """The refusal every clinical guard raises for the platform admin.

    One message for the whole surface, so an operator reading the 403 learns
    the rule (administer accounts, clinics and enrollment at /api/admin/*; do
    not read charts) instead of a misleading "you are not assigned".
    """
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail=SYSTEM_ADMIN_CLINICAL_DENIED_DETAIL
    )


def assert_not_system_admin(user: User) -> None:
    """Raise 403 when ``user`` is the platform admin.

    For the clinical routers that keep a local ownership helper (medications,
    vitals, labs, allergies, FHIR, plans, MDT): the helper calls this FIRST, so
    an "admin -> everything" shortcut cannot creep back in per file.
    """
    if getattr(user, "role", None) == "admin":
        raise system_admin_clinical_denied()


def assert_patient_access(db: Session, user: User, patient_id: int, clinic_id: int) -> None:
    """Raise 403 unless ``user`` may access ``patient_id`` within ``clinic_id``.

    No return value; success is "did not raise".
    """
    role = getattr(user, "role", None)
    user_id = getattr(user, "id", None)

    # System admin: REFUSED. Owner rule: "system administration does not
    # automatically become unrestricted clinical access". Until 2026-09-29 this
    # branch returned unconditionally, which made every route below it (45 call
    # sites) an admin chart reader, while routers with their own assignment
    # check (doctor-patient chart, plans, messages) refused the same session --
    # an inconsistent policy proven live on staging (admin user 136, patient 1).
    # Administrative work on a patient (enrollment state, phone, clinic,
    # discharge, deactivation) lives at /api/admin/patients and reads nothing
    # clinical. There is deliberately no break-glass here.
    if role == "admin":
        raise system_admin_clinical_denied()

    # Clinic admin: any patient enrolled in the resolved clinic. (Membership of
    # the admin in that clinic is enforced separately by require_clinic_admin;
    # here we bind the *patient* to the clinic.)
    if role == "clinic_admin":
        if (
            db.query(Patient.id)
            .filter(Patient.id == patient_id, Patient.clinic_id == clinic_id)
            .first()
        ):
            return
        raise _denied()

    # Patient: only their own record.
    if role == "patient":
        if (
            db.query(Patient.id)
            .filter(
                Patient.id == patient_id,
                Patient.clinic_id == clinic_id,
                Patient.user_id == user_id,
            )
            .first()
        ):
            return
        raise _denied()

    # Doctor: active assignment to this patient in this clinic.
    if role == "doctor":
        if (
            db.query(DoctorPatient.id)
            .filter(
                # status alone is not "active": production holds rows whose
                # episode has ended. Shared predicate, so this cannot drift.
                active_assignment_filter(
                    doctor_id=user_id, patient_id=patient_id, clinic_id=clinic_id
                )
            )
            .first()
        ):
            return
        raise _denied()

    # Nurse: an assigned visit, OR territorial responsibility.
    #
    # Visit scope alone is unreachable for community care: a patient who enrols
    # while being treated in a specialist centre has no visit yet, so the
    # territorial nurse could not see them and therefore could not create the
    # first visit. Territory closes that loop. It is NOT "lives in your area" —
    # see territorial_access, which additionally requires an active assignment
    # and current membership of the organisation holding it.
    if role == "nurse":
        if (
            db.query(NurseVisit.id)
            .filter(
                NurseVisit.assigned_nurse_user_id == user_id,
                NurseVisit.patient_id == patient_id,
            )
            .first()
        ):
            return
        if has_territorial_access(db, user_id=user_id, role=role, patient_id=patient_id):
            return
        raise _denied()

    # GP / family doctor: territorial responsibility only. A GP has no
    # DoctorPatient assignment — that models the specialist relationship — so
    # community continuity is their sole basis here.
    if role == "gp":
        if has_territorial_access(db, user_id=user_id, role=role, patient_id=patient_id):
            return
        raise _denied()

    # Caregiver: an active link to this patient that the caregiver accepted.
    if role == "caregiver":
        if (
            db.query(CaregiverLink.id)
            .filter(granted_caregiver_link_filter(caregiver_user_id=user_id, patient_id=patient_id))
            .first()
        ):
            return
        raise _denied()

    # Cross-clinic referral READ is deliberately NOT handled here. It is a
    # separate, audited subsystem: every same-clinic ownership check above is
    # strict, and a viewing clinic reads an origin clinic's patient ONLY through
    # app/api/endpoints/cross_clinic.py, which verifies an active (non-revoked)
    # cross_clinic_access grant inline and reads the origin record via
    # app.db.cross_clinic_read.origin_clinic_read() under the origin clinic's RLS
    # context (READ-ONLY). Keeping that path out of this guard is intentional: it
    # makes every general endpoint — reads and writes — strictly clinic-isolated,
    # and confines the audited cross-clinic widening to one explicit place.
    raise _denied()
