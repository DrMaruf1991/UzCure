"""
Clinic Admin API Endpoints
==========================
Panel for clinic administrators to manage patients and doctor assignments.

Endpoints:
- GET  /patients          - List clinic's patients
- POST /patients          - Add new patient
- GET  /patients/{id}     - Get patient details
- PUT  /patients/{id}     - Update patient
- POST /patients/{id}/assign   - Assign to doctor
- POST /patients/{id}/unassign - Unassign from doctor
- POST /doctors           - Create doctor in clinic
- DELETE /doctors/{doctor_user_id} - Remove doctor from clinic
- GET  /doctors           - List clinic's doctors
- GET  /stats             - Clinic statistics
"""

import logging
from datetime import date, datetime, timezone
from typing import List, Optional

from pydantic import BaseModel

from app.api.deps import require_clinic_admin
from app.schemas.responses import GenericEndpointResponse
from app.api.deps.tenant import get_current_clinic_id
from app.core.config import settings
from app.core.exception_handler import AppException
from app.core.otp_service import otp_service
from app.services.admin_audit import record_admin_action
from app.services.doctor_specialty import (
    NoPendingSpecialtyChange,
    assign_specialty,
    canonicalize_specialty,
    confirm_declared_specialty,
    doctors_with_pending_specialty_change,
    pending_specialty_change,
    resolve_specialty_change,
    propose_specialty,
)
from app.services.specialty_domains import SPECIALTY_DOMAINS
from app.core.encryption import hash_field
from app.core.messages import MessageKey, get_message
from app.db.database import get_db
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.password_setup_token import PasswordSetupToken
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from app.domain.plan.lifecycle import PlanStatus
from app.services.sms_async import enqueue_sms
from app.services.temporary_password import issue_temporary_password, revoke_all_sessions
from app.schemas.auth import TemporaryCredentialsResponse
from app.schemas.clinic_admin import (
    PatientGender,
    ClinicPatientCreate,
    ClinicPatientUpdate,
    ClinicPatientResponse,
    ClinicPatientListResponse,
    ClinicDoctorCreate,
    ClinicDoctorResponse,
    ClinicDoctorCreatedResponse,
    ClinicDoctorListResponse,
    ClinicDoctorDetailResponse,
    ClinicDoctorUpdate,
    DoctorSpecialtyAssignRequest,
    DoctorSpecialtyResponse,
    DoctorSpecialtyReviewRequest,
    ClinicInfoResponse,
    ClinicInfoUpdateRequest,
    PatientAssignRequest,
    PatientAssignResponse,
    PatientUnassignRequest,
    ClinicStatsResponse,
    JoinRequestResponse,
    JoinRequestListResponse,
    JoinRequestApprovalRequest,
    DoctorVerificationRequest,
    DoctorVerificationResponse,
    SoftDeleteResponse,
)
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from sqlalchemy import and_
from app.services.doctor_specialty import public_specialty

logger = logging.getLogger(__name__)
router = APIRouter()

REOPENABLE_MEMBERSHIP_STATUSES = {"left", "rejected"}


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================


def _collect_scalar_ids(rows) -> list[int]:
    ids: list[int] = []
    for row in rows:
        if isinstance(row, tuple):
            ids.append(int(row[0]))
        elif hasattr(row, "patient_id"):
            ids.append(int(row.patient_id))
        else:
            ids.append(int(row))
    return ids


def _load_doctor_users_by_id(
    db: Session,
    user_ids: list[int] | set[int],
    *,
    active_only: bool,
) -> dict[int, User]:
    """Load only authoritative doctor-role users from a mixed membership set."""
    unique_ids = list(dict.fromkeys(int(user_id) for user_id in user_ids))
    if not unique_ids:
        return {}
    users = db.query(User).filter(User.id.in_(unique_ids)).all()
    return {
        user.id: user
        for user in users
        if user.role == "doctor" and (user.is_active or not active_only)
    }


def _require_doctor_user(
    db: Session,
    user_id: int,
    *,
    active_only: bool = False,
) -> User:
    doctor_user = _load_doctor_users_by_id(db, [user_id], active_only=active_only).get(user_id)
    if doctor_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.DOCTOR_NOT_FOUND),
        )
    return doctor_user


def _other_clinic_membership(
    db: Session, doctor_user_id: int, clinic_id: int
) -> DoctorClinicMembership | None:
    """The doctor's membership at any clinic but this one, in any status.

    Any past or present tie to another clinic means the account is not this
    clinic's to claim. "First login" is not proof of a fresh account: every
    administrator reset sets must_change_password, so a doctor another clinic
    reset and then removed would otherwise look unclaimed.
    """
    return (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == doctor_user_id,
            DoctorClinicMembership.clinic_id != clinic_id,
        )
        .first()
    )


def _refuse_if_active_elsewhere(
    db: Session, doctor_user_id: int, clinic_id: int, *, actor_role: str, refusal: MessageKey
) -> None:
    """One clinic's admin must not change an account another clinic relies on (D3).

    A doctor active at another clinic is the system administrator's to change.
    """
    if actor_role == "admin":
        return
    elsewhere = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == doctor_user_id,
            DoctorClinicMembership.clinic_id != clinic_id,
            DoctorClinicMembership.status == "active",
        )
        .first()
    )
    if elsewhere:
        raise AppException.forbidden(refusal)


def _require_clinic_doctor(
    db: Session,
    doctor_user_id: int,
    clinic_id: int,
    *,
    actor_role: str,
    active_only: bool = True,
) -> User:
    """A clinic admin governs only doctors attached to their own clinic.

    `Doctor` is a platform-wide profile, so without this a clinic admin could
    verify, un-verify, re-classify or reset any doctor on the platform by id.

    An invitation is only the clinic's own say-so: any clinic admin can create
    one by typing a phone number. Until the doctor accepts, it governs them only
    while the account is still in first-login state and has no tie to any other
    clinic, i.e. an account nobody has claimed yet, such as one this clinic just
    created. Anything else would let one clinic un-verify, re-classify or take
    over a doctor another clinic, or the doctor, relies on. A doctor's own join
    request is the same until the admin approves it. A system administrator
    spans all clinics.
    """
    user = _require_doctor_user(db, doctor_user_id, active_only=active_only)
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == doctor_user_id,
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status.in_(["active", "invited"]),
        )
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.DOCTOR_NOT_FOUND),
        )
    if membership.status == "active" or actor_role == "admin":
        return user
    first_login = user.hashed_password == "!PENDING_REGISTRATION" or bool(user.must_change_password)
    if not first_login or _other_clinic_membership(db, doctor_user_id, clinic_id):
        raise AppException.forbidden(
            MessageKey.DOCTOR_JOIN_REQUEST_NOT_APPROVED
            if membership.initiated_by == "doctor"
            else MessageKey.DOCTOR_INVITATION_NOT_ACCEPTED
        )
    return user


def _require_verified_doctor(db: Session, doctor_user_id: int) -> None:
    """A patient is handed only to a doctor whose credentials someone checked."""
    doctor = db.query(Doctor).filter(Doctor.user_id == doctor_user_id).first()
    if not doctor or not doctor.is_verified:
        raise AppException.unprocessable(MessageKey.CANNOT_ASSIGN_UNVERIFIED)


def _require_system_admin_for_specialty(user: User) -> None:
    """A doctor's specialty is confirmed by the system admin, never a clinic admin (ADD-SPEC-010).

    Clinic admins still see the specialty and its status in the doctor lists and detail.
    """
    if user.role != "admin":
        raise AppException.forbidden(MessageKey.SPECIALTY_CONFIRMED_BY_SYSTEM_ADMIN)


def _unknown_specialty(exc: ValueError) -> AppException:
    field = "subspecialties" if str(exc) == "unsupported_subspecialty" else "specialty"
    return AppException.unprocessable(
        MessageKey.UNKNOWN_SPECIALTY,
        details=[{"field": field, "allowed": sorted(SPECIALTY_DOMAINS)}],
    )


def _active_doctor_memberships(
    db: Session,
    clinic_id: int,
) -> tuple[list[DoctorClinicMembership], dict[int, User]]:
    """Return active memberships whose linked active user is really a doctor."""
    memberships = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status == "active",
        )
        .all()
    )
    users = _load_doctor_users_by_id(
        db,
        [membership.doctor_user_id for membership in memberships],
        active_only=True,
    )
    return (
        [membership for membership in memberships if membership.doctor_user_id in users],
        users,
    )


def _normalize_uz_phone(raw_phone: str) -> str:
    cleaned = otp_service.clean_phone(raw_phone)
    if not cleaned.isdigit() or len(cleaned) < 9:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.INVALID_PHONE_NUMBER))
    if len(cleaned) > 12:
        cleaned = cleaned[-12:]
    if len(cleaned) == 9:
        cleaned = f"998{cleaned}"
    if len(cleaned) != 12 or not cleaned.startswith("998"):
        raise HTTPException(status_code=400, detail=get_message(MessageKey.INVALID_PHONE_FORMAT_UZ))
    return f"+{cleaned}"


# D1 (host half): THE PATIENT RECORD HOLDS THE SEX IT WAS GIVEN, IN THE ENGINE'S FORMAT.
#
# ClinicPatientCreate/ClinicPatientUpdate accept `gender` (PatientGender: "male" |
# "female") and both handlers dropped it, and every response hardcoded gender=None
# ("Add if Patient model has gender"): the column exists (patients.gender_identity,
# v801) and the plan engine reads it as the patient-record source
# (patient_context_snapshot.py `gender_as_recorded`), so the record never stated a sex
# and the engine's comparison of sources (patient_sex.py, PATIENT_SEX_SOURCES_DISAGREE)
# had nothing to compare the composer's submitted sex with. Staging 2026-10-11: 7/7
# patients with gender_identity NULL. The submitted value is stored exactly as the
# engine's sex vocabulary spells it (patient_sex.SEXES), never mapped or inferred.
def record_patient_sex(patient: Patient, gender: PatientGender) -> None:
    patient.gender_identity = PatientGender(gender).value


def recorded_patient_sex(patient: Patient) -> str | None:
    value = getattr(patient, "gender_identity", None)
    return value if value in {g.value for g in PatientGender} else None


# SYSTEM ADMINISTRATION IS NOT CLINICAL ACCESS (owner requirement 2026-09-29). These
# routes admit role "admin" (require_clinic_admin) beside clinic_admin. Measured
# 2026-10-11 (tests/api/test_system_admin_gets_no_clinical_route.py, derived sweep):
# GET /api/clinic/patients/{id} answered the system admin 200 with the patient's
# diagnosis. For that role every patient answer carries administrative fields only,
# and a diagnosis cannot be written.
SYSTEM_ADMIN_ROLE = "admin"


def _clinical_content_visible(viewer) -> bool:
    return getattr(viewer, "role", None) != SYSTEM_ADMIN_ROLE


def _refuse_clinical_write_by_system_admin(viewer, patient_data) -> None:
    if not _clinical_content_visible(viewer) and getattr(patient_data, "diagnosis", None):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System administration does not write clinical content (diagnosis).",
        )


def _clinic_patient_answer(
    patient: Patient,
    viewer,
    *,
    user,
    assignment,
    doctor_name,
    has_active_plan: bool,
) -> ClinicPatientResponse:
    """THE one place a clinic patient answer is built (guard:
    tests/api/test_system_admin_gets_no_clinical_route.py). Clinical fields reach
    only a clinical-administration viewer; the system admin gets the
    administrative fields and nothing clinical."""
    return ClinicPatientResponse(
        id=patient.id,
        user_id=patient.user_id or 0,
        full_name=user.full_name if user else None,
        phone=user.phone if user else None,
        gender=recorded_patient_sex(patient),
        diagnosis=patient.diagnosis if _clinical_content_visible(viewer) else None,
        assigned_doctor_id=assignment.doctor_id if assignment else None,
        assigned_doctor_name=doctor_name,
        assignment_status=assignment.status if assignment else None,
        has_active_plan=has_active_plan,
        created_at=patient.enrolled_at,
    )


def _build_patient_response(patient: Patient, db: Session, viewer=None) -> ClinicPatientResponse:
    """Build patient response with assignment info."""
    # Get user info
    user = db.query(User).filter(User.id == patient.user_id).first() if patient.user_id else None

    # Get current assignment
    assignment = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(patient_id=patient.id, clinic_id=patient.clinic_id),
        )
        .first()
    )

    # Get doctor name if assigned
    doctor_name = None
    if assignment:
        doctor_user = _load_doctor_users_by_id(db, [assignment.doctor_id], active_only=True).get(
            assignment.doctor_id
        )
        if doctor_user is not None:
            doctor_name = doctor_user.full_name
        else:
            assignment = None

    # Check for active plan
    has_active_plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient.id,
            RehabPlan.clinic_id == patient.clinic_id,
            RehabPlan.status.in_(
                [PlanStatus.ACTIVE.value, PlanStatus.APPROVED.value, PlanStatus.DRAFT.value]
            ),
        )
        .first()
        is not None
    )

    return _clinic_patient_answer(
        patient, viewer, user=user, assignment=assignment, doctor_name=doctor_name,
        has_active_plan=has_active_plan,
    )


def _build_patient_responses_bulk(
    patients: list[Patient], db: Session, clinic_id: int, viewer=None
) -> list[ClinicPatientResponse]:
    """Batched equivalent of ``_build_patient_response`` for a page of patients.

    Emits a CONSTANT number of queries (4) regardless of the page size, instead of
    ~4 per patient. Field-for-field identical to the per-row builder.
    """
    if not patients:
        return []

    patient_ids = [p.id for p in patients]
    user_ids = [p.user_id for p in patients if p.user_id]

    users = (
        {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()} if user_ids else {}
    )

    # One active assignment per patient (mirrors the per-row .first()).
    assignment_by_patient: dict[int, DoctorPatient] = {}
    for a in (
        db.query(DoctorPatient)
        .filter(
            DoctorPatient.patient_id.in_(patient_ids),
            DoctorPatient.clinic_id == clinic_id,
            DoctorPatient.status == "active",
            DoctorPatient.episode_ended_at.is_(None),
        )
        .all()
    ):
        assignment_by_patient.setdefault(a.patient_id, a)

    doctor_ids = {a.doctor_id for a in assignment_by_patient.values()}
    doctor_users = _load_doctor_users_by_id(db, doctor_ids, active_only=True)
    assignment_by_patient = {
        patient_id: assignment
        for patient_id, assignment in assignment_by_patient.items()
        if assignment.doctor_id in doctor_users
    }

    active_plan_patient_ids = {
        pid
        for (pid,) in db.query(RehabPlan.patient_id)
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.status.in_(
                [PlanStatus.ACTIVE.value, PlanStatus.APPROVED.value, PlanStatus.DRAFT.value]
            ),
        )
        .all()
    }

    out: list[ClinicPatientResponse] = []
    for patient in patients:
        user = users.get(patient.user_id) if patient.user_id else None
        assignment = assignment_by_patient.get(patient.id)
        doctor_name = None
        if assignment:
            doctor_user = doctor_users.get(assignment.doctor_id)
            doctor_name = doctor_user.full_name if doctor_user else None
        out.append(
            _clinic_patient_answer(
                patient, viewer, user=user, assignment=assignment, doctor_name=doctor_name,
                has_active_plan=patient.id in active_plan_patient_ids,
            )
        )
    return out


def _resolve_active_patient_in_clinic(db: Session, patient_ref: int, clinic_id: int) -> Patient:
    """Resolve active patient by enrollment id first, then by user_id."""
    patient = (
        db.query(Patient)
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
        detail="Patient not found in this clinic",
    )


def _resolve_active_doctor_user_id_in_clinic(db: Session, doctor_ref: int, clinic_id: int) -> int:
    """Resolve active doctor in clinic by user_id first, then by doctors.id profile id."""
    doctor_user_id: int | None = None
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == doctor_ref,
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status == "active",
        )
        .first()
    )
    if membership:
        doctor_user_id = int(membership.doctor_user_id)
    else:
        doctor_profile = db.query(Doctor).filter(Doctor.id == doctor_ref).first()
        if doctor_profile:
            membership = (
                db.query(DoctorClinicMembership)
                .filter(
                    DoctorClinicMembership.doctor_user_id == doctor_profile.user_id,
                    DoctorClinicMembership.clinic_id == clinic_id,
                    DoctorClinicMembership.status == "active",
                )
                .first()
            )
            if membership:
                doctor_user_id = int(doctor_profile.user_id)

    # DoctorClinicMembership is also used to scope some clinic staff accounts.
    # Membership alone therefore proves clinic access, not clinical role. Enforce
    # the User role at the mutation boundary so a crafted request cannot assign
    # a patient to a clinic admin, nurse, or inactive account.
    if doctor_user_id is not None and _load_doctor_users_by_id(
        db, [doctor_user_id], active_only=True
    ).get(doctor_user_id):
        return doctor_user_id

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Doctor not found in this clinic",
    )


# ============================================================================
# PATIENT ENDPOINTS
# ============================================================================


class ClinicAnalyticsResponse(BaseModel):
    weeks: List[str]
    # Monday of each bucket in `time_zone`, ISO date. Prefer it over `weeks` labels.
    week_starts: List[date]
    time_zone: str
    new_patients: List[int]
    plans_generated: List[int]
    generated_at: datetime


@router.get("/analytics/timeseries", response_model=ClinicAnalyticsResponse)
def get_clinic_analytics(
    weeks: int = 12,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Clinic-scoped weekly trends: patients enrolled and plans generated per
    week for THIS clinic. Real counts from patients.enrolled_at and
    plan_generation_jobs (clinic_id-scoped) — no synthetic data."""
    from app.core.db_time import session_time_zone
    from app.models.plan_generation_job import PlanGenerationJob
    from app.services.analytics_timeseries import (
        REPORTING_TZ_NAME,
        bucket_counts,
        clamp_weeks,
        week_labels,
        week_start_dates,
        week_starts,
    )

    n = clamp_weeks(weeks)
    now = datetime.now(timezone.utc)
    starts = week_starts(now, n)
    naive_zone = session_time_zone(db)
    pts = [
        r[0]
        for r in db.query(Patient.enrolled_at)
        .filter(Patient.clinic_id == clinic_id, Patient.enrolled_at >= starts[0])
        .all()
    ]
    plans = [
        r[0]
        for r in db.query(PlanGenerationJob.created_at)
        .filter(
            PlanGenerationJob.clinic_id == clinic_id,
            PlanGenerationJob.created_at >= starts[0],
            PlanGenerationJob.status == "succeeded",
        )
        .all()
    ]
    return ClinicAnalyticsResponse(
        weeks=week_labels(starts),
        week_starts=week_start_dates(starts),
        time_zone=REPORTING_TZ_NAME,
        new_patients=bucket_counts(pts, starts, naive_zone),
        plans_generated=bucket_counts(plans, starts, naive_zone),
        generated_at=now,
    )


@router.get("/patients", response_model=ClinicPatientListResponse)
def list_clinic_patients(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    search: Optional[str] = None,
    assigned: Optional[bool] = None,
    has_plan: Optional[bool] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """List all patients in the clinic with pagination and filters.

    Filters:
      assigned: bool — restrict to assigned (true) or unassigned (false).
      has_plan: bool — restrict to patients with an active plan (true) or without (false).
    """
    query = db.query(Patient).filter(
        Patient.clinic_id == clinic_id, Patient.enrollment_status == "active"
    )

    # Search by phone (exact via hash) or by name substring (decrypt + python filter).
    # Encrypted columns cannot be SQL-pattern-matched.
    name_needle: Optional[str] = None
    if search:
        s = search.strip()
        if s:
            from app.core.encryption import hash_field

            phone_hash = hash_field(s)
            phone_match_user_ids = [
                uid for (uid,) in db.query(User.id).filter(User.phone_hash == phone_hash).all()
            ]
            if phone_match_user_ids:
                query = query.filter(Patient.user_id.in_(phone_match_user_ids))
            else:
                name_needle = s.lower()

    # Filter by assignment status
    if assigned is not None:
        active_doctor_memberships, _ = _active_doctor_memberships(db, clinic_id)
        active_doctor_ids = [membership.doctor_user_id for membership in active_doctor_memberships]
        assigned_patient_rows = (
            db.query(DoctorPatient.patient_id)
            .filter(
                DoctorPatient.clinic_id == clinic_id,
                DoctorPatient.status == "active",
                DoctorPatient.episode_ended_at.is_(None),
                DoctorPatient.doctor_id.in_(active_doctor_ids),
            )
            .all()
            if active_doctor_ids
            else []
        )
        assigned_patient_ids = _collect_scalar_ids(assigned_patient_rows)

        if assigned:
            query = query.filter(Patient.id.in_(assigned_patient_ids))
        else:
            query = query.filter(~Patient.id.in_(assigned_patient_ids))

    # Filter by active-plan presence
    if has_plan is not None:
        active_plan_patient_rows = (
            db.query(RehabPlan.patient_id)
            .filter(
                RehabPlan.clinic_id == clinic_id,
                RehabPlan.status.in_(
                    [PlanStatus.ACTIVE.value, PlanStatus.APPROVED.value, PlanStatus.DRAFT.value]
                ),
            )
            .all()
        )
        active_plan_patient_ids = _collect_scalar_ids(active_plan_patient_rows)

        if has_plan:
            query = query.filter(Patient.id.in_(active_plan_patient_ids))
        else:
            query = query.filter(~Patient.id.in_(active_plan_patient_ids))

    if name_needle is not None:
        # Decrypt-and-filter path (no SQL pattern match on encrypted columns).
        # Bounded by clinic-scope so cost stays small.
        from sqlalchemy.orm import joinedload as _joinedload

        candidates = (
            query.options(_joinedload(Patient.user)).order_by(Patient.enrolled_at.desc()).all()
        )
        filtered = [
            p
            for p in candidates
            if p.user and p.user.full_name and name_needle in p.user.full_name.lower()
        ]
        total = len(filtered)
        pages = (total + per_page - 1) // per_page
        start = (page - 1) * per_page
        patients = filtered[start : start + per_page]
    else:
        total = query.count()
        pages = (total + per_page - 1) // per_page
        patients = (
            query.order_by(Patient.enrolled_at.desc())
            .offset((page - 1) * per_page)
            .limit(per_page)
            .all()
        )

    return ClinicPatientListResponse(
        patients=_build_patient_responses_bulk(patients, db, clinic_id, viewer=current_user),
        total=total,
        page=page,
        per_page=per_page,
        pages=pages,
    )


@router.post("/patients", response_model=ClinicPatientResponse, status_code=status.HTTP_201_CREATED)
def create_clinic_patient(
    patient_data: ClinicPatientCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Create a new patient in the clinic."""
    _refuse_clinical_write_by_system_admin(current_user, patient_data)
    user: Optional[User] = None
    is_new_user = False
    normalized_phone: Optional[str] = None

    if patient_data.phone:
        normalized_phone = _normalize_uz_phone(patient_data.phone)
        phone_hash = hash_field(normalized_phone)
        user = db.query(User).filter(User.phone_hash == phone_hash).first()

    if user is not None and user.role != "patient":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Provided contact is already linked to a non-patient account",
        )

    if user is None:
        user = User(
            role="patient",
            hashed_password="!PENDING_REGISTRATION",
            is_active=True,
            phone_verified=False,
        )
        user.full_name = patient_data.full_name
        if normalized_phone:
            user.phone = normalized_phone
        db.add(user)
        db.flush()
        is_new_user = True
    # An existing user keeps their name: it is one users row every clinic sees,
    # so only the patient or a platform admin may change it.

    # One enrollment per (user, clinic): a repeat add reuses and reactivates it.
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == user.id, Patient.clinic_id == clinic_id)
        .first()
    )
    if patient is None:
        patient = Patient(
            clinic_id=clinic_id,
            user_id=user.id,
            diagnosis=patient_data.diagnosis,
            enrollment_status="active",
        )
        db.add(patient)
    else:
        patient.enrollment_status = "active"
        patient.discharged_at = None
    if patient_data.gender is not None:
        record_patient_sex(patient, patient_data.gender)
    db.flush()

    if patient_data.doctor_id:
        try:
            doctor_user_id = _resolve_active_doctor_user_id_in_clinic(
                db, patient_data.doctor_id, clinic_id
            )
        except HTTPException:
            doctor_user_id = None

        already_assigned = doctor_user_id is not None and (
            db.query(DoctorPatient)
            .filter(
                active_assignment_filter(
                    doctor_id=doctor_user_id, patient_id=patient.id, clinic_id=clinic_id
                )
            )
            .first()
        )
        if doctor_user_id is not None and not already_assigned:
            _require_verified_doctor(db, doctor_user_id)
            has_primary = (
                db.query(DoctorPatient)
                .filter(
                    DoctorPatient.patient_id == patient.id,
                    DoctorPatient.clinic_id == clinic_id,
                    DoctorPatient.role == "primary",
                    DoctorPatient.status == "active",
                    DoctorPatient.episode_ended_at.is_(None),
                )
                .first()
            )
            db.add(
                DoctorPatient(
                    clinic_id=clinic_id,
                    patient_id=patient.id,
                    doctor_id=doctor_user_id,
                    role="specialist" if has_primary else "primary",
                    status="active",
                    assigned_by_user_id=current_user.id,
                )
            )

    db.commit()
    db.refresh(patient)

    # Send one-time setup link if the patient has no password yet.
    if user and normalized_phone:
        needs_setup = is_new_user or (user.hashed_password == "!PENDING_REGISTRATION")
        if needs_setup:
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

    logger.info(
        f"[ClinicAdmin] Patient {patient.id} created by admin {current_user.id} in clinic {clinic_id}"
    )
    record_admin_action(
        db,
        actor=current_user,
        action="create",
        resource_type="patient",
        resource_id=patient.id,
        detail=f"clinic_id={clinic_id}",
    )
    return _build_patient_response(patient, db, viewer=current_user)


@router.get("/patients/{patient_id}", response_model=ClinicPatientResponse)
def get_clinic_patient(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get patient details."""
    patient = (
        db.query(Patient)
        .filter(
            Patient.id == patient_id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )

    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found in this clinic"
        )

    return _build_patient_response(patient, db, viewer=current_user)


@router.put("/patients/{patient_id}", response_model=ClinicPatientResponse)
def update_clinic_patient(
    patient_id: int,
    patient_data: ClinicPatientUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update patient information."""
    _refuse_clinical_write_by_system_admin(current_user, patient_data)
    patient = (
        db.query(Patient)
        .filter(
            Patient.id == patient_id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )

    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found in this clinic"
        )

    if patient_data.diagnosis:
        patient.diagnosis = patient_data.diagnosis
    if patient_data.gender is not None:
        record_patient_sex(patient, patient_data.gender)

    if patient.user_id:
        user = db.query(User).filter(User.id == patient.user_id).first()
        if user:
            if patient_data.full_name:
                user.full_name = patient_data.full_name
            if patient_data.phone:
                user.phone = _normalize_uz_phone(patient_data.phone)

    db.commit()
    db.refresh(patient)

    record_admin_action(
        db,
        actor=current_user,
        action="update",
        resource_type="patient",
        resource_id=patient_id,
        detail=f"clinic_id={clinic_id}",
    )
    return _build_patient_response(patient, db, viewer=current_user)


@router.delete("/patients/{patient_id}", response_model=SoftDeleteResponse)
def delete_clinic_patient(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Soft-delete a patient enrollment; keep DB row for monitoring/audit."""
    patient = (
        db.query(Patient)
        .filter(
            Patient.id == patient_id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PATIENT_NOT_FOUND)
        )

    now = datetime.now(timezone.utc)
    patient.enrollment_status = "discharged"
    patient.discharged_at = now

    # Close all active doctor assignments for this patient.
    active_assignments = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(patient_id=patient.id, clinic_id=clinic_id),
        )
        .all()
    )
    for assignment in active_assignments:
        assignment.status = "completed"
        assignment.episode_ended_at = now
        assignment.ended_reason = "patient_discharged"

    db.commit()
    logger.info(
        "[ClinicAdmin] Patient %s discharged by admin %s — closed %d assignments",
        patient.id,
        current_user.id,
        len(active_assignments),
    )
    record_admin_action(
        db,
        actor=current_user,
        action="delete",
        resource_type="patient",
        resource_id=patient_id,
        detail=f"clinic_id={clinic_id}",
    )
    return SoftDeleteResponse(
        success=True,
        message=f"Patient enrollment archived. {len(active_assignments)} assignment(s) closed.",
    )


@router.post("/patients/{patient_id}/assign", response_model=PatientAssignResponse)
def assign_patient_to_doctor(
    patient_id: int,
    assign_data: PatientAssignRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Assign a patient to a doctor."""
    # Verify patient exists in clinic
    patient = _resolve_active_patient_in_clinic(db, patient_id, clinic_id)

    doctor_user_id = _resolve_active_doctor_user_id_in_clinic(db, assign_data.doctor_id, clinic_id)
    _require_verified_doctor(db, doctor_user_id)

    # Check for existing active assignment
    existing = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(patient_id=patient.id, clinic_id=clinic_id),
        )
        .first()
    )

    if existing:
        if existing.doctor_id == doctor_user_id:
            return PatientAssignResponse(
                success=True,
                patient_id=patient.id,
                doctor_id=doctor_user_id,
                message="Patient already assigned to this doctor",
            )
        # Close existing assignment
        existing.status = "transferred"
        existing.episode_ended_at = datetime.now(timezone.utc)
        existing.ended_reason = "reassigned_by_admin"

    # Create new assignment — first one becomes primary so the patient has a
    # named doctor in their app even before any messages are exchanged.
    has_primary = (
        db.query(DoctorPatient)
        .filter(
            DoctorPatient.patient_id == patient.id,
            DoctorPatient.clinic_id == clinic_id,
            DoctorPatient.role == "primary",
            DoctorPatient.status == "active",
            DoctorPatient.episode_ended_at.is_(None),
        )
        .first()
    )
    assignment = DoctorPatient(
        clinic_id=clinic_id,
        patient_id=patient.id,
        doctor_id=doctor_user_id,
        role="specialist" if has_primary else "primary",
        status="active",
        assigned_by_user_id=current_user.id,
    )
    db.add(assignment)
    db.commit()

    doctor_user = db.query(User).filter(User.id == doctor_user_id).first()
    doctor_name = doctor_user.full_name if doctor_user else "Unknown"

    logger.info(
        f"[ClinicAdmin] Patient {patient.id} assigned to doctor {doctor_user_id} by admin {current_user.id}"
    )

    record_admin_action(
        db,
        actor=current_user,
        action="assign",
        resource_type="patient",
        resource_id=patient_id,
        detail=f"clinic_id={clinic_id}",
    )
    return PatientAssignResponse(
        success=True,
        patient_id=patient.id,
        doctor_id=doctor_user_id,
        message=f"Patient assigned to Dr. {doctor_name}",
    )


@router.post("/patients/{patient_id}/unassign", response_model=PatientAssignResponse)
def unassign_patient_from_doctor(
    patient_id: int,
    unassign_data: PatientUnassignRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Unassign a patient from their current doctor."""
    patient = _resolve_active_patient_in_clinic(db, patient_id, clinic_id)

    # Get the LIVE assignment: status='active' AND episode not ended. Same
    # "active assignment" definition as /doctor-patient/my, /assign, unassign and
    # verify_doctor_owns_patient — without the episode_ended_at guard, .first()
    # could pick a row left status='active' with episode_ended_at set (legacy
    # data, or an ended episode) and "unassign" that already-closed row while the
    # real live assignment keeps showing the patient as assigned.
    assignment = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(patient_id=patient.id, clinic_id=clinic_id),
        )
        .first()
    )

    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active assignment found for this patient",
        )

    doctor_id = assignment.doctor_id

    # Close assignment
    assignment.status = "completed"
    assignment.episode_ended_at = datetime.now(timezone.utc)
    assignment.ended_reason = unassign_data.reason or "unassigned_by_admin"

    db.commit()

    logger.info(
        f"[ClinicAdmin] Patient {patient.id} unassigned from doctor {doctor_id} by admin {current_user.id}"
    )

    record_admin_action(
        db,
        actor=current_user,
        action="unassign",
        resource_type="patient",
        resource_id=patient_id,
        detail=f"clinic_id={clinic_id}",
    )
    return PatientAssignResponse(
        success=True,
        patient_id=patient.id,
        doctor_id=doctor_id,
        message="Patient unassigned successfully",
    )


# ============================================================================
# DOCTOR ENDPOINTS
# ============================================================================


@router.post(
    "/doctors", response_model=ClinicDoctorCreatedResponse, status_code=status.HTTP_201_CREATED
)
def create_clinic_doctor(
    doctor_data: ClinicDoctorCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Find-or-create a doctor and attach to this clinic.

    - Phone not found  → new user created (role=doctor, active membership, setup SMS sent).
    - Phone found as doctor → existing user invited (invited membership).
      If they still have !PENDING_REGISTRATION password, setup SMS is also sent,
      and a temporary password is returned only if they have no tie to another clinic.
    - Phone found as non-doctor → 409 conflict.
    """
    normalized_phone = _normalize_uz_phone(doctor_data.phone)
    specialty = (doctor_data.specialty or "").strip() or None
    if specialty:
        try:
            specialty = canonicalize_specialty(specialty)
        except ValueError as exc:
            raise _unknown_specialty(exc) from exc

    existing_user = db.query(User).filter(User.phone_hash == hash_field(normalized_phone)).first()

    is_new_user = existing_user is None
    if is_new_user:
        user = User(
            phone=normalized_phone,
            full_name=doctor_data.full_name.strip(),
            role="doctor",
            hashed_password="!PENDING_REGISTRATION",
            is_active=True,
            phone_verified=False,
        )
        db.add(user)
        db.flush()
    else:
        if existing_user.role != "doctor":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Phone is already registered to a non-doctor account",
            )
        user = existing_user

    needs_setup = is_new_user or user.hashed_password == "!PENDING_REGISTRATION"
    # A never-activated account with any tie to another clinic stays the
    # doctor's to set up through their own SMS link: a working password here
    # would hand this admin an account another clinic relies on.
    issues_credentials = is_new_user or (
        needs_setup and _other_clinic_membership(db, user.id, clinic_id) is None
    )
    credentials = {}
    if issues_credentials:
        temporary_password, password_expires_at = issue_temporary_password(user)
        credentials = {
            "login": normalized_phone,
            "temporary_password": temporary_password,
            "password_expires_at": password_expires_at,
            "must_change_password": True,
        }

    # Ensure Doctor profile exists. Creating an account is not a credential
    # check: the doctor stays unverified until POST /doctors/{id}/verify.
    doctor_profile = db.query(Doctor).filter(Doctor.user_id == user.id).first()
    if not doctor_profile:
        doctor_profile = Doctor(user_id=user.id, is_verified=False)
        db.add(doctor_profile)
        db.flush()
        if specialty and current_user.role == "admin":
            assign_specialty(
                db,
                doctor_profile,
                specialty,
                None,
                actor_user_id=current_user.id,
                reason="assigned_by_system_admin",
            )
        elif specialty:
            # A clinic admin may say what the doctor practises; the system-admin policy
            # confirms it (ADD-SPEC-010).
            propose_specialty(
                db,
                doctor_profile,
                specialty,
                None,
                actor_user_id=current_user.id,
                reason="proposed_by_clinic_admin",
            )

    # Handle clinic membership
    existing_membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == user.id,
            DoctorClinicMembership.clinic_id == clinic_id,
        )
        .first()
    )

    action = "created"
    if existing_membership:
        if existing_membership.status == "active":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Doctor is already an active member of this clinic",
            )
        if existing_membership.status == "invited":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Doctor already has a pending invitation for this clinic",
            )
        if existing_membership.status == "suspended":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Doctor membership is suspended — resolve first",
            )
        if existing_membership.status in REOPENABLE_MEMBERSHIP_STATUSES:
            # Always re-invite regardless of whether the user is new or existing.
            existing_membership.status = "invited"
            existing_membership.initiated_by = "admin"
            existing_membership.title = doctor_data.title or existing_membership.title
            existing_membership.employment_type = (
                doctor_data.employment_type or existing_membership.employment_type or "employee"
            )
            existing_membership.invited_by_user_id = current_user.id
            existing_membership.left_at = None
            existing_membership.joined_at = None
            membership = existing_membership
            action = "reopened"
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unexpected membership status: {existing_membership.status}",
            )
    else:
        # Both new and existing doctors start as "invited" — admin approves separately.
        membership = DoctorClinicMembership(
            doctor_user_id=user.id,
            clinic_id=clinic_id,
            status="invited",
            title=doctor_data.title or "Doctor",
            employment_type=doctor_data.employment_type or "employee",
            is_primary_membership=False,
            initiated_by="admin",
            invited_by_user_id=current_user.id,
        )
        db.add(membership)
        action = "created" if is_new_user else "invited"

    db.commit()
    db.refresh(doctor_profile)

    # Send one-time setup link if doctor has no password yet.
    sms_dispatched = False
    if needs_setup:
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

    logger.info(
        "[ClinicAdmin] Doctor %s (%s) by admin %s in clinic %s — action=%s sms=%s",
        user.id,
        action,
        current_user.id,
        clinic_id,
        action,
        sms_dispatched,
    )

    record_admin_action(
        db,
        actor=current_user,
        action="create",
        resource_type="doctor",
        resource_id=user.id,
        detail=f"clinic_id={clinic_id}",
    )
    return ClinicDoctorCreatedResponse(
        id=doctor_profile.id,
        user_id=user.id,
        full_name=user.full_name,
        specialty=public_specialty(doctor_profile.specialty),
        is_verified=doctor_profile.is_verified,
        patient_count=0,
        active_plans_count=0,
        sms_dispatched=sms_dispatched,
        action=action,
        **credentials,
    )


@router.delete("/doctors/{doctor_user_id}", response_model=GenericEndpointResponse)
def remove_clinic_doctor_membership(
    doctor_user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Remove doctor from clinic — ends membership and closes active patient assignments.

    Works for both active and invited (pending) memberships.
    Does NOT delete the User or Doctor profile — doctor can join other clinics.
    """
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == doctor_user_id,
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status.in_(["active", "invited"]),
        )
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active or pending membership found for this doctor in this clinic",
        )
    _require_doctor_user(db, doctor_user_id)

    now = datetime.now(timezone.utc)
    was_active = membership.status == "active"
    membership.status = "left"
    membership.left_at = now

    # Only previously active memberships have patient assignments to close.
    active_assignments = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
        )
        .all()
        if was_active
        else []
    )
    for assignment in active_assignments:
        assignment.status = "transferred"
        assignment.episode_ended_at = now
        assignment.ended_reason = "doctor_removed_from_clinic"

    db.commit()
    logger.info(
        "[ClinicAdmin] Doctor %s removed by admin %s from clinic %s — closed %d assignments",
        doctor_user_id,
        current_user.id,
        clinic_id,
        len(active_assignments),
    )
    record_admin_action(
        db,
        actor=current_user,
        action="delete",
        resource_type="doctor_membership",
        resource_id=doctor_user_id,
        detail=f"clinic_id={clinic_id}",
    )
    return {
        "status": "doctor_detached",
        "doctor_user_id": doctor_user_id,
        "clinic_id": clinic_id,
        "closed_assignments": len(active_assignments),
    }


@router.get("/doctors", response_model=ClinicDoctorListResponse)
def list_clinic_doctors(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
    search: Optional[str] = None,
):
    """List all doctors in the clinic with their patient counts."""
    memberships, users_by_id = _active_doctor_memberships(db, clinic_id)

    needle = (search or "").strip().lower()

    # Batch-load everything for the membership set in a CONSTANT number of queries
    # (was ~4 queries per doctor -> a per-row N+1).
    doctor_user_ids = list(users_by_id)
    profiles_by_user = (
        {d.user_id: d for d in db.query(Doctor).filter(Doctor.user_id.in_(doctor_user_ids)).all()}
        if doctor_user_ids
        else {}
    )
    # One query each; aggregate per doctor in Python (constant query count).
    patient_counts: dict[int, int] = {}
    if doctor_user_ids:
        for a in (
            db.query(DoctorPatient)
            .filter(
                DoctorPatient.doctor_id.in_(doctor_user_ids),
                DoctorPatient.clinic_id == clinic_id,
                DoctorPatient.status == "active",
                DoctorPatient.episode_ended_at.is_(None),
            )
            .all()
        ):
            patient_counts[a.doctor_id] = patient_counts.get(a.doctor_id, 0) + 1
    active_plan_counts: dict[int, int] = {}
    if doctor_user_ids:
        for pl in (
            db.query(RehabPlan)
            .filter(
                RehabPlan.doctor_id.in_(doctor_user_ids),
                RehabPlan.clinic_id == clinic_id,
                RehabPlan.status.in_([PlanStatus.ACTIVE.value, PlanStatus.APPROVED.value]),
            )
            .all()
        ):
            active_plan_counts[pl.doctor_id] = active_plan_counts.get(pl.doctor_id, 0) + 1
    pending_review = doctors_with_pending_specialty_change(
        db, [profile.id for profile in profiles_by_user.values()]
    )

    doctor_responses = []
    for membership in memberships:
        uid = membership.doctor_user_id
        user = users_by_id.get(uid)
        doctor_profile = profiles_by_user.get(uid)

        if needle:
            full_name = (user.full_name if user else "") or ""
            specialty = (doctor_profile.specialty if doctor_profile else "") or ""
            id_text = str(doctor_profile.id if doctor_profile else uid)
            user_id_text = str(uid)
            if not (
                needle in full_name.lower()
                or needle in specialty.lower()
                or needle in id_text
                or needle in user_id_text
            ):
                continue

        doctor_responses.append(
            ClinicDoctorResponse(
                id=doctor_profile.id if doctor_profile else uid,
                user_id=uid,
                full_name=user.full_name if user else None,
                specialty=public_specialty(doctor_profile.specialty if doctor_profile else None),
                is_verified=doctor_profile.is_verified if doctor_profile else False,
                patient_count=patient_counts.get(uid, 0),
                active_plans_count=active_plan_counts.get(uid, 0),
                has_pending_specialty_change=(
                    doctor_profile is not None and doctor_profile.id in pending_review
                ),
            )
        )

    return ClinicDoctorListResponse(doctors=doctor_responses, total=len(doctor_responses))


@router.get("/doctors/{doctor_user_id}", response_model=ClinicDoctorDetailResponse)
def get_clinic_doctor_detail(
    doctor_user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == doctor_user_id,
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status.in_(["active", "invited"]),
        )
        .order_by(DoctorClinicMembership.id.desc())
        .first()
    )

    if not membership:
        membership = (
            db.query(DoctorClinicMembership)
            .filter(
                DoctorClinicMembership.doctor_user_id == doctor_user_id,
                DoctorClinicMembership.clinic_id == clinic_id,
            )
            .order_by(DoctorClinicMembership.id.desc())
            .first()
        )

    if not membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.DOCTOR_NOT_FOUND)
        )

    user = _require_doctor_user(db, doctor_user_id)
    doctor_profile = db.query(Doctor).filter(Doctor.user_id == doctor_user_id).first()
    patient_count = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
        )
        .count()
    )
    active_plans = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.doctor_id == doctor_user_id,
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.status.in_([PlanStatus.ACTIVE.value, PlanStatus.APPROVED.value]),
        )
        .count()
    )
    pending = pending_specialty_change(db, doctor_profile) if doctor_profile else None

    return ClinicDoctorDetailResponse(
        id=doctor_profile.id if doctor_profile else membership.doctor_user_id,
        user_id=doctor_user_id,
        full_name=user.full_name if user else None,
        phone=user.phone if user else None,
        specialty=public_specialty(doctor_profile.specialty if doctor_profile else None),
        is_verified=doctor_profile.is_verified if doctor_profile else False,
        is_active=user.is_active if user else False,
        membership_status=membership.status,
        title=membership.title,
        employment_type=membership.employment_type,
        patient_count=patient_count,
        active_plans_count=active_plans,
        license_number=getattr(doctor_profile, "license_number", None) if doctor_profile else None,
        license_expires_at=(
            getattr(doctor_profile, "license_expires_at", None) if doctor_profile else None
        ),
        specialty_status=getattr(doctor_profile, "specialty_status", None),
        pending_specialty_change=(
            {
                "specialty": pending.requested_specialty,
                "subspecialties": list(pending.requested_subspecialties or []),
                "requested_at": pending.created_at,
            }
            if pending
            else None
        ),
    )


@router.patch("/doctors/{doctor_user_id}", response_model=ClinicDoctorDetailResponse)
def update_clinic_doctor(
    doctor_user_id: int,
    payload: ClinicDoctorUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == doctor_user_id,
            DoctorClinicMembership.clinic_id == clinic_id,
        )
        .order_by(DoctorClinicMembership.id.desc())
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.DOCTOR_NOT_FOUND)
        )

    user = _require_doctor_user(db, doctor_user_id)
    # Name, phone and active flag live on the platform-wide account: a new phone
    # is where the forgot-password code goes, and is_active=False locks the
    # doctor out everywhere. Changing them takes a password reset's authority;
    # title and employment type are this clinic's own and need only the row.
    # active_only=False keeps a deactivated doctor re-activatable.
    if any(value is not None for value in (payload.full_name, payload.phone, payload.is_active)):
        _require_clinic_doctor(
            db, doctor_user_id, clinic_id, actor_role=current_user.role, active_only=False
        )
        _refuse_if_active_elsewhere(
            db,
            doctor_user_id,
            clinic_id,
            actor_role=current_user.role,
            refusal=MessageKey.DOCTOR_ACCOUNT_CHANGE_NOT_ALLOWED,
        )

    if payload.full_name is not None:
        user.full_name = payload.full_name
    if payload.phone is not None:
        normalized_phone = _normalize_uz_phone(payload.phone)
        existing = (
            db.query(User)
            .filter(User.phone_hash == hash_field(normalized_phone), User.id != user.id)
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=get_message(MessageKey.PHONE_ALREADY_REGISTERED),
            )
        user.phone = normalized_phone
    if payload.is_active is not None:
        user.is_active = payload.is_active
    if payload.title is not None:
        membership.title = payload.title
    if payload.employment_type is not None:
        membership.employment_type = payload.employment_type

    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="update",
        resource_type="doctor",
        resource_id=doctor_user_id,
        detail=f"clinic_id={clinic_id}",
    )
    return get_clinic_doctor_detail(
        doctor_user_id=doctor_user_id,
        db=db,
        current_user=current_user,
        clinic_id=clinic_id,
    )


@router.put("/doctors/{doctor_user_id}/specialty", response_model=DoctorSpecialtyResponse)
def set_clinic_doctor_specialty(
    doctor_user_id: int,
    payload: DoctorSpecialtyAssignRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Assign a doctor's specialty from the canonical list (GET /api/eb/specialties).

    The only clinic-admin write path for specialty: canonicalized, recorded in
    doctor_specialty_audits, and confirmed because an administrator set it.
    Unknown values answer 422 UNKNOWN_SPECIALTY with the allowed list.
    """
    _require_system_admin_for_specialty(current_user)
    _require_clinic_doctor(db, doctor_user_id, clinic_id, actor_role=current_user.role)
    doctor = db.query(Doctor).filter(Doctor.user_id == doctor_user_id).first()
    if doctor is None:
        doctor = Doctor(user_id=doctor_user_id)
        db.add(doctor)
        db.flush()
    try:
        assign_specialty(
            db,
            doctor,
            payload.specialty,
            payload.subspecialties,
            actor_user_id=current_user.id,
            reason="assigned_by_clinic_admin",
        )
    except ValueError as exc:
        raise _unknown_specialty(exc) from exc
    db.commit()

    record_admin_action(
        db,
        actor=current_user,
        action="set_specialty",
        resource_type="doctor",
        resource_id=doctor_user_id,
        detail=f"clinic_id={clinic_id}",
    )
    return DoctorSpecialtyResponse(
        doctor_user_id=doctor_user_id,
        specialty=public_specialty(doctor.specialty),
        subspecialties=list(doctor.subspecialties or []),
        specialty_status=doctor.specialty_status,
        specialty_version=doctor.specialty_version,
        specialty_confirmed_at=doctor.specialty_confirmed_at,
    )


@router.post("/doctors/{doctor_user_id}/specialty/review", response_model=DoctorSpecialtyResponse)
def review_clinic_doctor_specialty(
    doctor_user_id: int,
    payload: DoctorSpecialtyReviewRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Approve or reject the specialty change a verified doctor requested."""
    _require_system_admin_for_specialty(current_user)
    _require_clinic_doctor(db, doctor_user_id, clinic_id, actor_role=current_user.role)
    doctor = db.query(Doctor).filter(Doctor.user_id == doctor_user_id).first()
    try:
        if doctor is None:
            raise NoPendingSpecialtyChange()
        resolve_specialty_change(db, doctor, approve=payload.approve, actor_user_id=current_user.id)
    except NoPendingSpecialtyChange:
        raise AppException.not_found(MessageKey.SPECIALTY_REVIEW_NOT_FOUND)
    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="review_specialty",
        resource_type="doctor",
        resource_id=doctor_user_id,
        detail=f"clinic_id={clinic_id} approved={payload.approve} reason={(payload.reason or '')[:120]}",
    )
    return DoctorSpecialtyResponse(
        doctor_user_id=doctor_user_id,
        specialty=public_specialty(doctor.specialty),
        subspecialties=list(doctor.subspecialties or []),
        specialty_status=doctor.specialty_status,
        specialty_version=doctor.specialty_version,
        specialty_confirmed_at=doctor.specialty_confirmed_at,
    )


@router.post(
    "/doctors/{doctor_user_id}/reset-password", response_model=TemporaryCredentialsResponse
)
def reset_clinic_doctor_password(
    doctor_user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Issue a new temporary password and sign the doctor out everywhere.

    A doctor who also works at another clinic is refused. One clinic's admin
    must not be able to take over an account another clinic relies on. An
    invitation the doctor has not accepted is refused too (see
    `_require_clinic_doctor`), unless the account is still waiting for its
    first login and has no tie to any other clinic.
    """
    user = _require_clinic_doctor(db, doctor_user_id, clinic_id, actor_role=current_user.role)
    _refuse_if_active_elsewhere(
        db,
        doctor_user_id,
        clinic_id,
        actor_role=current_user.role,
        refusal=MessageKey.PASSWORD_RESET_NOT_ALLOWED,
    )
    password, expires_at = issue_temporary_password(user)
    revoke_all_sessions(db, user)
    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="reset_password",
        resource_type="doctor",
        resource_id=doctor_user_id,
        detail=f"clinic_id={clinic_id}",
    )
    return TemporaryCredentialsResponse(
        login=user.phone, temporary_password=password, password_expires_at=expires_at
    )


@router.get(
    "/doctors/{doctor_user_id}/patients",
    response_model=ClinicPatientListResponse,
    summary="List patients assigned to a clinic doctor",
    description=(
        "Returns active patient assignments for the given doctor, scoped to the "
        "current clinic. Useful for the doctor detail view."
    ),
)
def list_clinic_doctor_patients(
    doctor_user_id: int,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> ClinicPatientListResponse:
    _ = current_user
    doctor_pk = _resolve_active_doctor_user_id_in_clinic(db, doctor_user_id, clinic_id)

    # DoctorPatient.doctor_id stores users.id (see model docstring) — match
    # directly on user_id, no Doctor join needed.
    assignments_q = db.query(DoctorPatient.patient_id).filter(
        active_assignment_filter(doctor_id=doctor_pk, clinic_id=clinic_id),
    )
    patient_ids = _collect_scalar_ids(assignments_q.all())

    base_q = db.query(Patient).filter(
        Patient.clinic_id == clinic_id,
        Patient.enrollment_status == "active",
        Patient.id.in_(patient_ids) if patient_ids else False,
    )
    total = base_q.count()
    pages = (total + per_page - 1) // per_page if total else 0
    rows = (
        base_q.order_by(Patient.enrolled_at.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )

    return ClinicPatientListResponse(
        patients=[_build_patient_response(p, db, viewer=current_user) for p in rows],
        total=total,
        page=page,
        per_page=per_page,
        pages=pages,
    )


# ============================================================================
# STATISTICS ENDPOINT
# ============================================================================


@router.get("/stats", response_model=ClinicStatsResponse)
def get_clinic_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get clinic statistics for admin dashboard."""

    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    # Total patients
    total_patients = (
        db.query(Patient)
        .filter(Patient.clinic_id == clinic_id, Patient.enrollment_status == "active")
        .count()
    )

    # Total doctors. The membership table also scopes non-doctor clinic staff,
    # so membership count alone is not a clinical doctor count.
    active_doctor_memberships, active_doctor_users = _active_doctor_memberships(db, clinic_id)
    active_doctor_ids = list(active_doctor_users)
    total_doctors = len(active_doctor_memberships)

    # Active plans
    active_plans = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.status.in_([PlanStatus.ACTIVE.value, PlanStatus.APPROVED.value]),
        )
        .count()
    )

    # Unassigned patients
    assigned_patient_rows = (
        db.query(DoctorPatient.patient_id)
        .filter(
            DoctorPatient.clinic_id == clinic_id,
            DoctorPatient.status == "active",
            DoctorPatient.episode_ended_at.is_(None),
            DoctorPatient.doctor_id.in_(active_doctor_ids),
        )
        .all()
        if active_doctor_ids
        else []
    )
    assigned_patient_ids = _collect_scalar_ids(assigned_patient_rows)

    unassigned_patients = (
        db.query(Patient)
        .filter(
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
            ~Patient.id.in_(assigned_patient_ids),
        )
        .count()
    )

    # New patients this month
    patients_this_month = (
        db.query(Patient)
        .filter(Patient.clinic_id == clinic_id, Patient.enrolled_at >= month_start)
        .count()
    )

    # Plans created this month
    plans_this_month = (
        db.query(RehabPlan)
        .filter(RehabPlan.clinic_id == clinic_id, RehabPlan.created_at >= month_start)
        .count()
    )

    # Pending join requests (doctor-initiated, waiting admin approval)
    pending_memberships = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status == "invited",
            DoctorClinicMembership.initiated_by == "doctor",
        )
        .all()
    )
    pending_doctor_users = _load_doctor_users_by_id(
        db,
        [membership.doctor_user_id for membership in pending_memberships],
        active_only=True,
    )
    pending_join_requests = sum(
        membership.doctor_user_id in pending_doctor_users for membership in pending_memberships
    )

    # Unverified active doctors in clinic.
    unverified_doctors = (
        db.query(Doctor)
        .filter(
            Doctor.user_id.in_(active_doctor_ids),
            Doctor.is_verified == False,
        )
        .count()
        if active_doctor_ids
        else 0
    )

    # Active doctor-patient assignments
    total_active_assignments = (
        db.query(DoctorPatient)
        .filter(
            DoctorPatient.clinic_id == clinic_id,
            DoctorPatient.status == "active",
            DoctorPatient.episode_ended_at.is_(None),
            DoctorPatient.doctor_id.in_(active_doctor_ids),
        )
        .count()
        if active_doctor_ids
        else 0
    )

    # Doctors with at least one active patient
    doctors_with_patients = (
        db.query(DoctorPatient.doctor_id)
        .filter(
            DoctorPatient.clinic_id == clinic_id,
            DoctorPatient.status == "active",
            DoctorPatient.episode_ended_at.is_(None),
            DoctorPatient.doctor_id.in_(active_doctor_ids),
        )
        .distinct()
        .count()
        if active_doctor_ids
        else 0
    )

    # Plans in draft (pending doctor review/approval)
    plans_draft = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.status == PlanStatus.DRAFT.value,
        )
        .count()
    )

    return ClinicStatsResponse(
        total_patients=total_patients,
        total_doctors=total_doctors,
        active_plans=active_plans,
        unassigned_patients=unassigned_patients,
        patients_this_month=patients_this_month,
        plans_this_month=plans_this_month,
        pending_join_requests=pending_join_requests,
        unverified_doctors=unverified_doctors,
        total_active_assignments=total_active_assignments,
        doctors_with_patients=doctors_with_patients,
        plans_draft=plans_draft,
    )


# POST /clinic/invite-doctor removed — merged into POST /clinic/doctors
# (phone-based find-or-create handles both new and existing doctors)


# ============================================================================
# DOCTOR JOIN REQUESTS - Clinic Admin Endpoints
# ============================================================================


@router.get("/join-requests", response_model=JoinRequestListResponse)
def list_pending_join_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
    status_filter: Optional[str] = Query(None, description="invited | active | rejected | all"),
    initiated_by: Optional[str] = Query(
        "doctor",
        description="doctor (default) — requests admin approves; admin — invitations admin sent; all — both",
    ),
):
    """List clinic membership requests/invitations for admin.

    - initiated_by=doctor (default): doctor-sent join requests → admin approves/rejects
    - initiated_by=admin: admin-sent invitations → doctor accepts/rejects
    - initiated_by=all: everything
    """
    query = db.query(DoctorClinicMembership).filter(
        DoctorClinicMembership.clinic_id == clinic_id,
    )

    if initiated_by and initiated_by != "all":
        query = query.filter(DoctorClinicMembership.initiated_by == initiated_by)

    if status_filter and status_filter != "all":
        query = query.filter(DoctorClinicMembership.status == status_filter)
    elif not status_filter:
        query = query.filter(DoctorClinicMembership.status == "invited")

    memberships = query.order_by(DoctorClinicMembership.created_at.desc()).all()

    doctor_user_ids = {m.doctor_user_id for m in memberships}
    users_by_id = _load_doctor_users_by_id(db, doctor_user_ids, active_only=True)
    memberships = [m for m in memberships if m.doctor_user_id in users_by_id]
    doctor_user_ids = set(users_by_id)
    doctors_by_user_id: dict[int, Doctor] = {}
    if doctor_user_ids:
        doctors_by_user_id = {
            d.user_id: d for d in db.query(Doctor).filter(Doctor.user_id.in_(doctor_user_ids)).all()
        }
    clinic_row = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    clinic_name = clinic_row.name if clinic_row else None

    requests = []
    for m in memberships:
        doctor_user = users_by_id.get(m.doctor_user_id)
        doctor = doctors_by_user_id.get(m.doctor_user_id)
        requests.append(
            JoinRequestResponse(
                id=m.id,
                doctor_user_id=m.doctor_user_id,
                doctor_name=doctor_user.full_name if doctor_user else "Unknown",
                doctor_specialty=public_specialty(doctor.specialty if doctor else None),
                clinic_id=m.clinic_id,
                clinic_name=clinic_name,
                status=m.status,
                initiated_by=m.initiated_by,
                title=m.title,
                employment_type=m.employment_type,
                created_at=m.created_at,
            )
        )

    return JoinRequestListResponse(requests=requests, total=len(requests))


@router.post("/invitations/{membership_id}/cancel", response_model=GenericEndpointResponse)
def cancel_admin_invitation(
    membership_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Cancel an admin-initiated invitation that the doctor hasn't accepted yet."""
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.id == membership_id,
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.initiated_by == "admin",
            DoctorClinicMembership.status == "invited",
        )
        .first()
    )

    if not membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pending admin-initiated invitation not found",
        )
    _require_doctor_user(db, membership.doctor_user_id, active_only=True)

    membership.status = "rejected"
    membership.left_at = datetime.now(timezone.utc)
    db.commit()

    record_admin_action(
        db,
        actor=current_user,
        action="cancel",
        resource_type="invitation",
        resource_id=membership_id,
        detail=f"clinic_id={clinic_id}",
    )
    return {
        "status": "cancelled",
        "membership_id": membership_id,
        "message": "Invitation cancelled",
    }


@router.post("/join-requests/{membership_id}/approve", response_model=JoinRequestResponse)
def approve_join_request(
    membership_id: int,
    request: JoinRequestApprovalRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Approve a pending join request.

    Changes status from 'invited' to 'active'.
    """
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            and_(
                DoctorClinicMembership.id == membership_id,
                DoctorClinicMembership.clinic_id == clinic_id,
            )
        )
        .first()
    )

    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Join request not found")
    doctor_user = _require_doctor_user(db, membership.doctor_user_id, active_only=True)

    if membership.status != "invited":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot approve request with status: {membership.status}",
        )

    if membership.initiated_by != "doctor":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admin-initiated invitations are accepted by the doctor, not approved by admin.",
        )

    # Check clinic doctor limit
    from app.models.clinic import Clinic

    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()

    active_doctors = len(_active_doctor_memberships(db, clinic_id)[0])

    if clinic and active_doctors >= clinic.max_doctors:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Clinic has reached maximum doctor limit ({clinic.max_doctors})",
        )

    # Approve request
    membership.status = "active"
    if request.title:
        membership.title = request.title
    if request.employment_type:
        membership.employment_type = request.employment_type
    membership.joined_at = datetime.now(timezone.utc)

    # Accepting a membership is not a credential check: the doctor is verified
    # only through POST /doctors/{id}/verify (admin-hierarchy decision D1).
    doctor = db.query(Doctor).filter(Doctor.user_id == membership.doctor_user_id).first()
    if not doctor:
        doctor = Doctor(user_id=membership.doctor_user_id)
        db.add(doctor)

    db.commit()
    db.refresh(membership)

    record_admin_action(
        db,
        actor=current_user,
        action="approve",
        resource_type="join_request",
        resource_id=membership_id,
        detail=f"clinic_id={clinic_id}",
    )
    return JoinRequestResponse(
        id=membership.id,
        doctor_user_id=membership.doctor_user_id,
        doctor_name=doctor_user.full_name if doctor_user else "Unknown",
        doctor_specialty=public_specialty(doctor.specialty if doctor else None),
        clinic_id=membership.clinic_id,
        clinic_name=clinic.name if clinic else "Unknown",
        status=membership.status,
        initiated_by=membership.initiated_by,
        direction="outgoing",
        title=membership.title,
        employment_type=membership.employment_type,
        created_at=membership.created_at,
        action="approved",
        message="Join request approved successfully",
    )


@router.post("/join-requests/{membership_id}/reject", response_model=GenericEndpointResponse)
def reject_join_request(
    membership_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Reject a pending join request.

    Marks invitation as rejected (soft state change).
    """
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            and_(
                DoctorClinicMembership.id == membership_id,
                DoctorClinicMembership.clinic_id == clinic_id,
            )
        )
        .first()
    )

    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Join request not found")
    _require_doctor_user(db, membership.doctor_user_id, active_only=True)

    if membership.status != "invited":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot reject request with status: {membership.status}",
        )

    if membership.initiated_by != "doctor":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admin-initiated invitations are rejected by the doctor, not by admin.",
        )

    membership.status = "rejected"
    membership.left_at = datetime.now(timezone.utc)
    db.commit()

    record_admin_action(
        db,
        actor=current_user,
        action="reject",
        resource_type="join_request",
        resource_id=membership_id,
        detail=f"clinic_id={clinic_id}",
    )
    return {
        "success": True,
        "status": "rejected",
        "action": "rejected",
        "message": "Join request rejected",
        "membership_id": membership_id,
    }


# ============================================================================
# DOCTOR VERIFICATION - Clinic Admin
# ============================================================================


@router.post("/doctors/{doctor_user_id}/verify", response_model=DoctorVerificationResponse)
def verify_doctor_in_clinic(
    doctor_user_id: int,
    request: DoctorVerificationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_clinic_admin()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Clinic admin verifies a doctor in their clinic.

    The doctor must be an active member of this clinic, or invited to it while
    still waiting for a first login and with no tie to another clinic
    (see `_require_clinic_doctor`).
    Sets is_verified flag on Doctor model.
    """
    # A system administrator is not a treating doctor in the single-role model.
    user = _require_clinic_doctor(db, doctor_user_id, clinic_id, actor_role=current_user.role)

    # Get or create doctor profile
    doctor = db.query(Doctor).filter(Doctor.user_id == user.id).first()
    if not doctor:
        doctor = Doctor(user_id=user.id)
        db.add(doctor)

    # Apply verification
    if request.approve:
        doctor.is_verified = True
        doctor.verified_at = datetime.now(timezone.utc)
        doctor.verified_by_user_id = current_user.id
        doctor.license_number = request.license_number.strip()
        doctor.license_expires_at = request.license_expires_at
        confirm_declared_specialty(db, doctor, actor_user_id=current_user.id)
        response_status = "approved"
    else:
        doctor.is_verified = False
        doctor.verified_at = None
        doctor.verified_by_user_id = None
        response_status = "rejected"

    doctor.verification_note = request.note

    db.commit()
    db.refresh(doctor)

    record_admin_action(
        db,
        actor=current_user,
        action="verify",
        resource_type="doctor",
        resource_id=doctor_user_id,
        detail=f"clinic_id={clinic_id}",
    )
    return DoctorVerificationResponse(
        status=response_status,
        doctor_user_id=user.id,
        is_verified=doctor.is_verified,
        verified_at=doctor.verified_at,
        verified_by=doctor.verified_by_user_id,
        license_number=getattr(doctor, "license_number", None),
        license_expires_at=getattr(doctor, "license_expires_at", None),
    )


# ============================================================================
# CLINIC INFO (settings page)
# ============================================================================


@router.get(
    "/info",
    response_model=ClinicInfoResponse,
    summary="Get current clinic profile",
    description="Returns the clinic admin's own clinic profile for the Settings page.",
    responses={
        404: {"description": "Clinic not found"},
        503: {"description": "Database unavailable"},
    },
)
def get_clinic_info(
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_clinic_admin()),
    db: Session = Depends(get_db),
) -> ClinicInfoResponse:
    _ = current_user
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.CLINIC_NOT_FOUND),
        )
    return ClinicInfoResponse.model_validate(clinic)


@router.put(
    "/info",
    response_model=ClinicInfoResponse,
    summary="Update current clinic profile",
    description="Patch the clinic admin's own clinic profile. Name, address, "
    "city, phone, and email are editable.",
    responses={
        403: {"description": "Not a clinic admin"},
        404: {"description": "Clinic not found"},
    },
)
def update_clinic_info(
    payload: ClinicInfoUpdateRequest,
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_clinic_admin()),
    db: Session = Depends(get_db),
) -> ClinicInfoResponse:
    _ = current_user
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.CLINIC_NOT_FOUND),
        )

    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(clinic, field, value)

    db.add(clinic)
    db.commit()
    db.refresh(clinic)
    record_admin_action(
        db,
        actor=current_user,
        action="update",
        resource_type="clinic",
        resource_id=clinic_id,
    )
    return ClinicInfoResponse.model_validate(clinic)
