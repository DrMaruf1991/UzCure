"""
UzCure Doctor-Patient Assignment Endpoints
============================================
Strict ownership model:
- Doctors can ONLY see their assigned patients
- Admin can assign/unassign patients
- Verified doctors can self-assign (pilot mode)
"""

from datetime import date, datetime, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func
from sqlalchemy.orm import Session, joinedload

from app.db.database import get_db
from app.api.deps.tenant import get_active_doctor_membership
from app.models.doctor_patient import (
    DoctorPatient,
    active_assignment_filter,
)
from app.models.patient import Patient
from app.models.patient_referral import PatientReferral
from app.models.user import User
from app.api.deps import require_verified_doctor, get_user_id_as_int, get_current_clinic_id
from app.core.messages import get_message, MessageKey
from app.core.encryption import hash_field
from app.models.password_setup_token import PasswordSetupToken
from app.services.sms_async import enqueue_sms
from app.core.config import settings


from app.schemas.responses import (
    OwnershipCheckResponse,
    UnassignResponse,
    PatientChart,
    StatusResponse,
)
from app.services.patient_chart_service import build_patient_chart

import logging

logger = logging.getLogger(__name__)
router = APIRouter()


def _notify_patient_doctor_assigned(db: Session, *, patient_id: int, doctor_user_id: int) -> None:
    """Side-effect notify after a DoctorPatient row is committed.

    Never raises — failures are logged so the calling transaction is not
    rolled back if the router has a transient issue.
    """
    try:
        from app.services.notification_router import notify

        doctor = db.query(User).filter(User.id == doctor_user_id).first()
        doctor_name = (doctor.full_name if doctor else None) or "Doctor"
        notify(
            db,
            "doctor_assigned",
            patient_id=patient_id,
            title="Sizga shifokor biriktirildi",
            body=doctor_name,
            reference_type="doctor_patient",
            reference_id=None,
        )
    except Exception:
        logger.exception(
            "[doctor_patient] notify doctor_assigned failed patient=%s doctor=%s",
            patient_id,
            doctor_user_id,
        )


# =============================================================================
# SCHEMAS
# =============================================================================


class AssignPatientRequest(BaseModel):
    patient_id: int
    role: str = "primary"  # primary, specialist, consultant


class AssignmentResponse(BaseModel):
    id: int
    patient_id: int
    doctor_id: int
    role: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PatientSummary(BaseModel):
    patient_id: int
    patient_user_id: Optional[int]
    name: Optional[str]
    phone: Optional[str]
    diagnosis: Optional[str]
    assignment_role: str
    assigned_at: datetime
    # THE LANGUAGE "AUTOMATIC" WILL RESOLVE TO. The composer's language selector
    # defaults to automatic, which sends no `output_language`, and the server
    # then resolves from THIS field. The composer had no way to know that:
    # production job 28bcc48c recorded `requested: null, source: "patient",
    # resolved: "uz"`, so a doctor who wrote a Cyrillic case got a Latin plan
    # and could not have seen it coming from the screen. A default whose value
    # is invisible until after a five-minute generation is not a default the
    # doctor can consent to.
    primary_language: Optional[str] = None
    # Preserve the recorded identity value; this is not an inferred biological sex.
    gender_as_recorded: Optional[str] = None


class PatientDetail(BaseModel):
    patient_id: int
    patient_user_id: Optional[int]
    name: Optional[str]
    phone: Optional[str]
    diagnosis: Optional[str]
    assignment_role: str
    assigned_at: datetime
    # Extended fields can be added here


class ClinicPatientOption(BaseModel):
    patient_id: int
    patient_user_id: Optional[int]
    name: Optional[str]
    phone: Optional[str]
    diagnosis: Optional[str]
    is_assigned_to_me: bool
    assigned_doctors_count: int


class ImportReferralRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=32)
    diagnosis: Optional[str] = Field(default=None, max_length=500)
    referring_institution: Optional[str] = Field(default=None, max_length=500)
    referring_doctor: Optional[str] = Field(default=None, max_length=255)
    referring_department: Optional[str] = Field(default=None, max_length=100)
    referral_date: Optional[date] = None
    date_of_birth: Optional[date] = None
    external_patient_id: Optional[str] = Field(default=None, max_length=100)
    reason_for_referral: Optional[str] = Field(default=None, max_length=8000)
    current_medications: Optional[str] = Field(default=None, max_length=8000)
    allergies: Optional[str] = Field(default=None, max_length=4000)
    urgency: Literal["routine", "urgent", "emergency"] = "routine"


# =============================================================================
# OWNERSHIP HELPERS
# =============================================================================


def verify_doctor_owns_patient(
    db: Session, doctor_user_id: int, patient_id: int, clinic_id: int
) -> DoctorPatient:
    """
    Verify that the doctor is assigned to this patient.
    Raises 403 if not authorized.
    Returns the DoctorPatient link if valid.
    """
    link = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_user_id, patient_id=patient_id, clinic_id=clinic_id
            )
        )
        .first()
    )

    if not link:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.NOT_ASSIGNED_TO_PATIENT),
        )

    return link


def _resolve_patient_in_clinic(db: Session, patient_ref: int, clinic_id: int) -> Patient:
    """Resolve patient by enrollment id first, then by user_id in same clinic."""
    patient = (
        db.query(Patient)
        .options(joinedload(Patient.user))
        .filter(
            Patient.id == patient_ref,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )
    if patient:
        return patient

    patient = (
        db.query(Patient)
        .options(joinedload(Patient.user))
        .filter(
            Patient.user_id == patient_ref,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )
    if patient:
        return patient

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=get_message(MessageKey.PATIENT_NOT_FOUND),
    )


def get_patient_or_404(db: Session, patient_id: int, clinic_id: int) -> Patient:
    """Get patient by enrollment id OR patient user_id in clinic."""
    return _resolve_patient_in_clinic(db, patient_id, clinic_id)


def _resolve_or_enroll_patient(db: Session, patient_ref: int, clinic_id: int) -> Patient:
    """Resolve an active enrollment in clinic_id, or create/reactivate one.

    ``patient_ref`` may be either a ``Patient.id`` (enrollment row, possibly in
    another clinic) or a patient ``User.id``. If the underlying user has no
    enrollment in the current clinic, a new one is created so the doctor can
    assign them. An inactive enrollment in the current clinic is reactivated.
    """
    active_in_clinic = (
        db.query(Patient)
        .filter(
            Patient.id == patient_ref,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )
    if active_in_clinic:
        return active_in_clinic

    active_by_user = (
        db.query(Patient)
        .filter(
            Patient.user_id == patient_ref,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )
    if active_by_user:
        return active_by_user

    source_patient = db.query(Patient).filter(Patient.id == patient_ref).first()
    if source_patient is not None:
        user_id = source_patient.user_id
    else:
        patient_user = db.query(User).filter(User.id == patient_ref, User.role == "patient").first()
        user_id = patient_user.id if patient_user else None

    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.PATIENT_NOT_FOUND),
        )

    existing_in_clinic = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if existing_in_clinic is not None:
        existing_in_clinic.enrollment_status = "active"
        existing_in_clinic.discharged_at = None
        db.flush()
        return existing_in_clinic

    reference = source_patient or (db.query(Patient).filter(Patient.user_id == user_id).first())
    new_enrollment = Patient(
        user_id=user_id,
        clinic_id=clinic_id,
        enrollment_status="active",
        diagnosis=getattr(reference, "diagnosis", None),
    )
    db.add(new_enrollment)
    db.flush()
    return new_enrollment


# =============================================================================
# ENDPOINTS
# =============================================================================


@router.get("/clinic-patients", response_model=List[ClinicPatientOption])
def list_active_clinic_patients_for_assignment(
    current_user=Depends(require_verified_doctor()),
    search: Optional[str] = Query(default=None, min_length=1, max_length=120),
    only_unassigned_to_me: bool = Query(default=False),
    skip: int = Query(0, ge=0, description="Records to skip"),
    limit: int = Query(50, ge=1, le=500, description="Max records to return"),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Doctor can discover all active patients in the current clinic for assignment.

    Supports selecting by patient_id and search-based lookup from list.
    """
    doctor_id = get_user_id_as_int(current_user)
    trimmed_search = (search or "").strip()

    active_assignments = (
        db.query(
            DoctorPatient.patient_id.label("patient_id"),
            func.count(DoctorPatient.id).label("assigned_doctors_count"),
            func.max(case((DoctorPatient.doctor_id == doctor_id, 1), else_=0)).label(
                "is_assigned_to_me"
            ),
        )
        .filter(
            active_assignment_filter(clinic_id=clinic_id),
        )
        .group_by(DoctorPatient.patient_id)
        .subquery()
    )

    query = (
        db.query(
            Patient.id.label("patient_id"),
            Patient.user_id.label("patient_user_id"),
            User.encrypted_full_name.label("name"),
            User.encrypted_phone.label("phone"),
            Patient.diagnosis.label("diagnosis"),
            func.coalesce(active_assignments.c.assigned_doctors_count, 0).label(
                "assigned_doctors_count"
            ),
            func.coalesce(active_assignments.c.is_assigned_to_me, 0).label("is_assigned_to_me"),
        )
        .outerjoin(User, User.id == Patient.user_id)
        .outerjoin(active_assignments, active_assignments.c.patient_id == Patient.id)
        .filter(
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
    )

    if only_unassigned_to_me:
        query = query.filter(func.coalesce(active_assignments.c.is_assigned_to_me, 0) == 0)

    rows = query.order_by(Patient.id.desc()).all()

    if trimmed_search:
        needle = trimmed_search.lower()
        filtered_rows = []
        for row in rows:
            if needle in str(row.patient_id):
                filtered_rows.append(row)
                continue
            if needle in (row.name or "").lower():
                filtered_rows.append(row)
                continue
            if needle in (row.phone or "").lower():
                filtered_rows.append(row)
                continue
            if needle in (row.diagnosis or "").lower():
                filtered_rows.append(row)
                continue
        rows = filtered_rows

    rows = rows[skip : skip + limit]

    return [
        ClinicPatientOption(
            patient_id=row.patient_id,
            patient_user_id=row.patient_user_id,
            name=row.name,
            phone=row.phone,
            diagnosis=row.diagnosis,
            is_assigned_to_me=bool(row.is_assigned_to_me),
            assigned_doctors_count=int(row.assigned_doctors_count or 0),
        )
        for row in rows
    ]


@router.get("/my", response_model=List[PatientSummary])
def get_my_patients(
    current_user=Depends(require_verified_doctor()),
    skip: int = Query(0, ge=0, description="Records to skip"),  # MEDIUM-10 FIX
    # The roster is the doctor's authorised caseload and every doctor screen
    # reads it without paging; a default of 50 silently hid patients beyond
    # the newest fifty from the composer and Patient 360 (design board,
    # closing round). The ceiling stays 500.
    limit: int = Query(500, ge=1, le=500, description="Max records to return"),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get all patients assigned to the current verified doctor.

    Returns enriched patient list with assignment details.
    Doctor can ONLY see patients they are assigned to.
    """
    doctor_id = get_user_id_as_int(current_user)

    links = (
        db.query(DoctorPatient, Patient, User)
        .join(Patient, Patient.id == DoctorPatient.patient_id)
        .outerjoin(User, User.id == Patient.user_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_id, clinic_id=clinic_id),
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .order_by(DoctorPatient.created_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )

    result = []
    seen_patient_ids = set()
    for link, patient, user in links:
        # Defensive dedupe in case historical data creates duplicate active links.
        if patient.id in seen_patient_ids:
            continue
        seen_patient_ids.add(patient.id)

        assigned_at = getattr(link, "assigned_at", None) or getattr(link, "created_at", None)
        result.append(
            PatientSummary(
                patient_id=patient.id,
                patient_user_id=patient.user_id,
                name=user.full_name if user else None,
                phone=user.phone if user else None,
                diagnosis=patient.diagnosis,
                assignment_role=link.role,
                assigned_at=assigned_at,
                # So the composer can name what "automatic" resolves to before
                # the doctor presses Generate.
                primary_language=getattr(patient, "primary_language", None),
                gender_as_recorded=getattr(patient, "gender_identity", None),
            )
        )

    return result


def patient_detail(patient: Patient, link: DoctorPatient) -> PatientDetail:
    """The header of one assigned patient: who they are and how they are assigned."""
    return PatientDetail(
        patient_id=patient.id,
        patient_user_id=patient.user_id,
        name=patient.user.full_name if patient.user else None,
        phone=patient.user.phone if patient.user else None,
        diagnosis=patient.diagnosis,
        assignment_role=link.role,
        assigned_at=link.created_at,
    )


@router.get("/patient/{patient_id}", response_model=PatientDetail)
def get_patient_detail(
    patient_id: int,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get detailed info for a specific patient.

    OWNERSHIP ENFORCED: Doctor must be assigned to this patient.
    """
    doctor_id = get_user_id_as_int(current_user)

    # Get patient
    patient = get_patient_or_404(db, patient_id, clinic_id)

    # Verify ownership
    link = verify_doctor_owns_patient(db, doctor_id, patient.id, clinic_id)

    return patient_detail(patient, link)


@router.get("/patient/{patient_id}/chart", response_model=PatientChart)
def get_patient_chart(
    patient_id: int,
    lang: Optional[str] = Query(None),
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Aggregated clinical chart: real medications, recent symptoms, unresolved
    alerts, and MDT coordinator.

    OWNERSHIP ENFORCED: Doctor must be assigned to this patient.
    Alert strings are localized to ``lang`` (falls back to the doctor's
    ``preferred_language``).
    """
    doctor_id = get_user_id_as_int(current_user)
    patient = get_patient_or_404(db, patient_id, clinic_id)
    verify_doctor_owns_patient(db, doctor_id, patient.id, clinic_id)
    return build_patient_chart(db, patient, clinic_id, doctor_id=doctor_id, lang=lang)


@router.post("/assign", response_model=AssignmentResponse)
def assign_patient_to_doctor(
    request: AssignPatientRequest,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Self-assign a patient to the authenticated verified doctor.

    Doctor id is derived from the auth token — it is never accepted from the
    payload.
    """
    target_doctor_id = get_user_id_as_int(current_user)

    membership = get_active_doctor_membership(db, target_doctor_id, clinic_id)
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.DOCTOR_NOT_ACTIVE_MEMBER),
        )

    # Resolve patient; create a clinic enrollment if one does not yet exist.
    patient = _resolve_or_enroll_patient(db, request.patient_id, clinic_id)

    # Check if a LIVE assignment already exists. Must match the definition the
    # /my list uses (status='active' AND episode not ended): a row left
    # status='active' with episode_ended_at set is a closed episode, and must
    # not block starting a new one — otherwise a patient the doctor unassigned
    # (or a legacy inconsistent row) can never be re-assigned, and stays
    # invisible-but-blocking. See verify_doctor_owns_patient for the same rule.
    existing = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=target_doctor_id, patient_id=patient.id, clinic_id=clinic_id
            ),
        )
        .first()
    )

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.PATIENT_ALREADY_ASSIGNED),
        )

    # Create assignment
    assignment = DoctorPatient(
        patient_id=patient.id,
        doctor_id=target_doctor_id,
        role=request.role,
        clinic_id=clinic_id,
    )

    db.add(assignment)
    db.commit()
    db.refresh(assignment)

    _notify_patient_doctor_assigned(db, patient_id=patient.id, doctor_user_id=target_doctor_id)

    return AssignmentResponse(
        id=assignment.id,
        patient_id=assignment.patient_id,
        doctor_id=assignment.doctor_id,
        role=assignment.role,
        created_at=assignment.created_at,
    )


@router.delete("/unassign/{patient_id}", response_model=UnassignResponse)
def unassign_patient(
    patient_id: int,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Remove the authenticated doctor's assignment to a patient.

    Doctor id is derived from the auth token — it is never accepted from the
    payload or query string.
    """
    target_doctor_id = get_user_id_as_int(current_user)
    patient = get_patient_or_404(db, patient_id, clinic_id)

    # Find assignment
    live_assignments = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=target_doctor_id, patient_id=patient.id, clinic_id=clinic_id
            ),
        )
        .all()
    )

    if not live_assignments:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.ASSIGNMENT_NOT_FOUND),
        )

    # Close every live assignment for this doctor-patient pair (normally one;
    # closing all is defensive against historical duplicates). Do not delete
    # rows: messages.doctor_patient_id has a NOT NULL FK — close the lifecycle.
    _ended_at = datetime.now(timezone.utc)
    for assignment in live_assignments:
        assignment.status = "inactive"
        assignment.episode_ended_at = _ended_at
        if assignment.episode_started_at is None:
            assignment.episode_started_at = assignment.assigned_at or assignment.created_at
        assignment.ended_reason = "unassigned"
    db.commit()

    try:
        from app.services.notification_router import notify

        notify(
            db,
            "doctor_unassigned",
            patient_id=patient.id,
            template_key="doctor_unassigned",
            template_params={},
            reference_type="doctor_patient",
            reference_id=assignment.id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request itself still succeeds -- failing the patient's action because a notification could not be sent would be worse -- but the failure is no longer silent.
        logger.exception("notification dispatch failed")

    return {"status": "unassigned", "patient_id": patient.id, "doctor_id": target_doctor_id}


@router.get("/check/{patient_id}", response_model=OwnershipCheckResponse)
def check_ownership(
    patient_id: int,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Check if current doctor is assigned to a patient.

    Returns ownership status without raising error.
    Useful for UI to determine available actions.
    """
    doctor_id = get_user_id_as_int(current_user)

    patient = get_patient_or_404(db, patient_id, clinic_id)

    # THE SAME predicate enforcement uses. A weaker copy here reported a
    # discharged patient as owned while every enforcement path denied it.
    link = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_id, patient_id=patient.id, clinic_id=clinic_id
            )
        )
        .first()
    )

    return {
        "patient_id": patient.id,
        "is_assigned": link is not None,
        "is_owner": link is not None,
        "role": link.role if link else None,
    }


# =============================================================================
# COMPOSITE: ADD PATIENT WITH PLAN
# =============================================================================
from app.models.rehab_plan import RehabPlan
import json as _json


@router.post("/add-patient-with-plan", response_model=StatusResponse)
def add_patient_with_plan(
    request: dict,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Add patient and attach a generated plan in one step."""
    doctor_id = get_user_id_as_int(current_user)
    membership = get_active_doctor_membership(db, doctor_id, clinic_id)
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.DOCTOR_NOT_ACTIVE_MEMBER),
        )
    patient_name = request.get("patient_name", "")
    patient_phone = request.get("patient_phone", "")
    generated_plan = request.get("generated_plan", {})

    # Find or create user/patient
    existing_user = None
    if patient_phone:
        phone_hash = hash_field(patient_phone)
        existing_user = db.query(User).filter(User.phone_hash == phone_hash).first()

    if existing_user and existing_user.role != "patient":
        raise HTTPException(
            status_code=409,
            detail=get_message(MessageKey.PHONE_LINKED_NON_PATIENT),
        )

    if existing_user:
        patient = (
            db.query(Patient)
            .filter(Patient.user_id == existing_user.id, Patient.clinic_id == clinic_id)
            .first()
        )
        if not patient:
            patient = Patient(user_id=existing_user.id, clinic_id=clinic_id)
            db.add(patient)
            db.flush()
        # Rename only a patient this clinic already has; the name is shared by every clinic.
        elif patient_name and existing_user.full_name != patient_name:
            existing_user.full_name = patient_name
    else:
        new_user = User(
            role="patient",
            hashed_password="!PENDING_REGISTRATION",
        )
        new_user.full_name = patient_name
        if patient_phone:
            new_user.phone = patient_phone
        db.add(new_user)
        db.flush()
        patient = Patient(user_id=new_user.id, clinic_id=clinic_id)
        db.add(patient)
        db.flush()

    # Assign doctor-patient link
    # LIVE links only. Matching an ENDED episode here meant re-adding a
    # previously discharged patient found the stale row, skipped creating a new
    # link, and left the doctor with no active assignment — the patient silently
    # unassigned. The partial unique index covers live rows only, so creating a
    # fresh link alongside a closed episode is exactly what history expects.
    existing_link = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_id, patient_id=patient.id, clinic_id=clinic_id
            )
        )
        .first()
    )
    new_link_created = False
    if not existing_link:
        link = DoctorPatient(doctor_id=doctor_id, patient_id=patient.id, clinic_id=clinic_id)
        db.add(link)
        new_link_created = True

    # Save plan if provided
    if generated_plan:
        from app.services.rehab_plan_lifecycle import demote_other_current_plans

        demote_other_current_plans(db, patient_id=patient.id, clinic_id=clinic_id)
        plan = RehabPlan(
            patient_id=patient.id,
            doctor_id=doctor_id,
            clinic_id=clinic_id,
            diagnosis=generated_plan.get("diagnosis", ""),
            # Canonical lifecycle status (DRAFT→VALIDATED→APPROVED→DELIVERED).
            # "pending_approval" is non-canonical: RehabPlan._validate_status +
            # the v984 CHECK constraint REJECT it → 500. "validated" = awaiting
            # doctor approval, and is NOT patient-visible.
            status="validated",
            is_current_version=True,
            ai_raw_response=_json.dumps(generated_plan)
            if isinstance(generated_plan, dict)
            else generated_plan,
        )
        db.add(plan)

    db.commit()

    if new_link_created:
        _notify_patient_doctor_assigned(db, patient_id=patient.id, doctor_user_id=doctor_id)

    invite_token = f"invite_{patient.id}_{doctor_id}"
    return {
        "status": "success",
        "patient_id": patient.id,
        "invite_url": f"/join/{invite_token}",
    }


# =============================================================================
# IMPORT REFERRAL — Create patient from referral + assign to doctor + SMS
# =============================================================================


@router.post("/import-referral")
def import_referral_patient(
    payload: ImportReferralRequest,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Import a referred patient.

    If a user with the given phone already exists:
      - Reuse the user, ensure clinic enrollment + doctor assignment.
      - Send setup SMS only if password is still pending.
    If no user exists:
      - Create user, patient, enrollment, assignment, and send SMS.
    Phone is optional. Without phone, no SMS is dispatched.
    """
    doctor_id = get_user_id_as_int(current_user)

    membership = get_active_doctor_membership(db, doctor_id, clinic_id)
    if not membership:
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.DOCTOR_NOT_ACTIVE_MEMBER)
        )

    full_name = payload.full_name.strip()
    if not full_name:
        raise HTTPException(
            status_code=422, detail=get_message(MessageKey.PATIENT_FULL_NAME_REQUIRED)
        )

    normalized_phone: Optional[str] = payload.phone.strip() if payload.phone else None

    user: Optional[User] = None
    created_new_user = False
    if normalized_phone:
        user = db.query(User).filter(User.phone_hash == hash_field(normalized_phone)).first()
        if user and user.role != "patient":
            raise HTTPException(
                status_code=409,
                detail=get_message(MessageKey.PHONE_LINKED_NON_PATIENT),
            )

    if user is None:
        user = User(
            role="patient",
            is_active=True,
            hashed_password="!PENDING_REGISTRATION",
            phone_verified=False,
        )
        user.full_name = full_name
        if normalized_phone:
            user.phone = normalized_phone
            user.phone_hash = hash_field(normalized_phone)
        db.add(user)
        db.flush()
        created_new_user = True
    else:
        # Reactivate suspended patient — reset password so SMS setup link is sent
        if not user.is_active:
            user.is_active = True
            user.hashed_password = "!PENDING_REGISTRATION"
        if normalized_phone and user.phone != normalized_phone:
            user.phone = normalized_phone

    # Ensure patient enrollment in current clinic
    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == user.id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        patient = Patient(
            user_id=user.id,
            clinic_id=clinic_id,
            diagnosis=payload.diagnosis,
            date_of_birth=payload.date_of_birth,
            external_patient_code=(
                payload.external_patient_id.strip() if payload.external_patient_id else None
            ),
            enrollment_status="active",
        )
        db.add(patient)
        db.flush()
    else:
        patient.enrollment_status = "active"
        patient.discharged_at = None
        # Rename only a patient this clinic already has; the name is shared by every clinic.
        if user.full_name != full_name:
            user.full_name = full_name
        if payload.diagnosis:
            patient.diagnosis = payload.diagnosis
        if payload.date_of_birth:
            patient.date_of_birth = payload.date_of_birth
        if payload.external_patient_id:
            patient.external_patient_code = payload.external_patient_id.strip()

    referral = PatientReferral(
        clinic_id=clinic_id,
        patient_id=patient.id,
        imported_by_doctor_id=doctor_id,
        referring_institution=(
            payload.referring_institution.strip() if payload.referring_institution else None
        ),
        referring_doctor=payload.referring_doctor.strip() if payload.referring_doctor else None,
        referring_department=(
            payload.referring_department.strip() if payload.referring_department else None
        ),
        referral_date=payload.referral_date,
        reason_for_referral=(
            payload.reason_for_referral.strip() if payload.reason_for_referral else None
        ),
        current_medications=(
            payload.current_medications.strip() if payload.current_medications else None
        ),
        allergies=payload.allergies.strip() if payload.allergies else None,
        urgency=payload.urgency,
    )
    db.add(referral)

    # Ensure assignment to current doctor
    existing_assignment = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_id, patient_id=patient.id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    new_assignment_created = False
    if not existing_assignment:
        db.add(
            DoctorPatient(
                doctor_id=doctor_id,
                patient_id=patient.id,
                clinic_id=clinic_id,
                role="primary",
                status="active",
                assigned_at=datetime.now(timezone.utc),
                assigned_by_user_id=doctor_id,
            )
        )
        new_assignment_created = True

    db.commit()

    if new_assignment_created:
        _notify_patient_doctor_assigned(db, patient_id=patient.id, doctor_user_id=doctor_id)

    # SMS setup link if account still needs password setup
    sms_dispatched = False
    needs_setup = created_new_user or (user.hashed_password == "!PENDING_REGISTRATION")
    if needs_setup and normalized_phone:
        db.query(PasswordSetupToken).filter(
            PasswordSetupToken.user_id == user.id,
            PasswordSetupToken.is_used.is_(False),
        ).update({"is_used": True})
        setup_token = PasswordSetupToken.create_for_user(user.id)
        db.add(setup_token)
        db.flush()
        setup_url = f"{settings.APP_BASE_URL}/sp/{setup_token.token}"
        enqueue_sms(
            db,
            phone=normalized_phone,
            template_name="account_setup_link",
            template_params={"url": setup_url},
            dedupe_key=f"account_setup:{user.id}:{setup_token.token}",
        )
        db.commit()
        sms_dispatched = True

    return {
        "status": "imported",
        "referral_id": referral.id,
        "patient_id": patient.id,
        "user_id": user.id,
        "created_new_user": created_new_user,
        "sms_dispatched": sms_dispatched,
    }
