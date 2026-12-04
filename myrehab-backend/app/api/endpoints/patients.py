from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.api.deps.patient_access import assert_not_system_admin
from app.api.deps import (
    get_current_clinic_id,
    get_current_user,
    get_user_id_as_int,
    require_verified_doctor,
)
from app.api.deps.tenant import get_active_doctor_membership
from app.core.config import settings
from app.core.encryption import hash_field
from app.core.exception_handler import AppException
from app.core.messages import MessageKey, get_message
from app.core.otp_service import otp_service
from app.db.database import get_db
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.password_setup_token import PasswordSetupToken
from app.models.patient import Patient
from app.models.user import User
from app.schemas.patient import (
    CreatePatientRequest,
    CreatePatientResponse,
    PatientAssignedDoctorItem,
    PatientAssignedDoctorsResponse,
    PatientResponse,
    PatientPutRequest,
    PatientPatchRequest,
    PatientDeleteResponse,
)
from app.services.admin_audit import record_phi_read
from app.services.sms_async import enqueue_sms
from app.services.doctor_specialty import public_specialty

router = APIRouter()


def _normalize_uz_phone(raw_phone: str) -> str:
    cleaned = otp_service.clean_phone(raw_phone)
    return "+998" + cleaned[-9:]


def _get_patient_or_404(db: Session, patient_id: int, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient)
        .options(joinedload(Patient.user))
        .filter(Patient.id == patient_id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))
    return patient


def _get_current_patient_or_404(token_data, db: Session, clinic_id: int) -> Patient:
    if token_data.role != "patient":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.ONLY_PATIENTS_ENDPOINT),
        )

    user_id = token_data.id
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=get_message(MessageKey.INVALID_AUTH_TOKEN),
        )

    patient = (
        db.query(Patient)
        .options(joinedload(Patient.user))
        .filter(Patient.user_id == int(user_id), Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.PROFILE_NOT_FOUND),
        )
    return patient


def _build_patient_me_response(db: Session, patient: Patient, clinic_id: int) -> dict:
    # Resolve doctor display name without leaking doctor's internal user_id to
    # the patient. doctor_id was previously surfaced and let a patient enumerate
    # other doctor accounts; doctor_name is the only piece the patient needs.
    assignment_row = (
        db.query(DoctorPatient, User.encrypted_full_name.label("doctor_name"))
        .outerjoin(User, User.id == DoctorPatient.doctor_id)
        .filter(
            active_assignment_filter(patient_id=patient.id, clinic_id=clinic_id),
        )
        .order_by(func.coalesce(DoctorPatient.assigned_at, DoctorPatient.created_at).desc())
        .first()
    )

    doctor_name = assignment_row.doctor_name if assignment_row else None

    return {
        "id": patient.id,
        "user_id": patient.user_id,
        "doctor_name": doctor_name,
        "diagnosis": patient.diagnosis,
        "name": patient.user.full_name if patient.user else None,
        "phone": patient.user.phone if patient.user else None,
        "primary_language": getattr(patient, "primary_language", None),
    }


def _ensure_doctor_or_admin_access_to_patient(
    db: Session, current_user, patient_id: int, clinic_id: int
) -> None:
    # Name kept for its call sites; the "or admin" half is gone. A system admin
    # administers the enrollment at /api/admin/patients/{id} and never reads
    # the record (diagnosis, treating doctor) through this router.
    assert_not_system_admin(current_user)
    doctor_id = current_user.id if isinstance(current_user.id, int) else int(current_user.id)
    is_assigned = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_id, patient_id=patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    if not is_assigned:
        raise HTTPException(status_code=403, detail="Not authorized for this patient")


@router.get("/me", response_model=PatientResponse, tags=["Patient App"])
def get_my_patient_profile(
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    patient = _get_current_patient_or_404(token_data=token_data, db=db, clinic_id=clinic_id)
    return _build_patient_me_response(db=db, patient=patient, clinic_id=clinic_id)


@router.put("/me", response_model=PatientResponse, tags=["Patient App"])
def update_my_profile_put(
    data: PatientPutRequest,
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    patient = _get_current_patient_or_404(token_data=token_data, db=db, clinic_id=clinic_id)

    normalized_phone = _normalize_uz_phone(data.phone)
    patient.diagnosis = data.diagnosis
    if data.primary_language is not None:
        patient.primary_language = data.primary_language

    user = patient.user
    if user is None and patient.user_id:
        user = db.query(User).filter(User.id == patient.user_id).first()
    if user:
        user.full_name = data.name
        user.phone = normalized_phone

    db.commit()
    db.refresh(patient)
    return _build_patient_me_response(db=db, patient=patient, clinic_id=clinic_id)


@router.patch("/me", response_model=PatientResponse, tags=["Patient App"])
def update_my_profile_patch(
    data: PatientPatchRequest,
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    patient = _get_current_patient_or_404(token_data=token_data, db=db, clinic_id=clinic_id)

    normalized_phone = _normalize_uz_phone(data.phone) if data.phone is not None else None
    if data.diagnosis is not None:
        patient.diagnosis = data.diagnosis
    if data.primary_language is not None:
        patient.primary_language = data.primary_language

    user = patient.user
    if user is None and patient.user_id:
        user = db.query(User).filter(User.id == patient.user_id).first()
    if user:
        if data.name is not None:
            user.full_name = data.name
        if normalized_phone is not None:
            user.phone = normalized_phone

    db.commit()
    db.refresh(patient)
    return _build_patient_me_response(db=db, patient=patient, clinic_id=clinic_id)


@router.get("/me/doctors", response_model=PatientAssignedDoctorsResponse, tags=["Patient App"])
def get_my_assigned_doctors(
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> PatientAssignedDoctorsResponse:
    if token_data.role != "patient":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.ONLY_PATIENTS_ENDPOINT),
        )

    user_id = token_data.id
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=get_message(MessageKey.INVALID_AUTH_TOKEN),
        )

    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == int(user_id),
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.PROFILE_NOT_FOUND),
        )

    rows = (
        db.query(DoctorPatient, User, Doctor)
        .join(User, User.id == DoctorPatient.doctor_id)
        .outerjoin(Doctor, Doctor.user_id == DoctorPatient.doctor_id)
        .filter(
            active_assignment_filter(patient_id=patient.id, clinic_id=clinic_id),
            User.role == "doctor",
            User.is_active.is_(True),
        )
        .order_by(func.coalesce(DoctorPatient.assigned_at, DoctorPatient.created_at).desc())
        .all()
    )

    # Defensive de-duplication: keep latest active assignment per doctor for stable UI.
    seen_doctor_ids: set[int] = set()
    doctors: list[PatientAssignedDoctorItem] = []
    for assignment, doctor_user, doctor_profile in rows:
        if doctor_user.id in seen_doctor_ids:
            continue
        seen_doctor_ids.add(doctor_user.id)
        doctors.append(
            PatientAssignedDoctorItem(
                doctor_user_id=doctor_user.id,
                full_name=doctor_user.full_name,
                specialty=public_specialty(doctor_profile.specialty if doctor_profile else None),
                assignment_role=assignment.role,
                assigned_at=assignment.assigned_at or assignment.created_at,
                is_verified=bool(doctor_profile.is_verified) if doctor_profile else False,
            )
        )

    return PatientAssignedDoctorsResponse(patient_id=patient.id, doctors=doctors)


def _send_setup_sms(db: Session, user, phone: str) -> None:
    """Commit a fresh one-time password-setup link for `user` and queue its SMS."""
    # Invalidate any lingering unused tokens so only the fresh one is valid.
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
        phone=phone,
        template_name="account_setup_link",
        template_params={"url": setup_url},
        dedupe_key=f"account_setup:{user.id}:{setup_token.token}",
    )
    db.commit()


@router.post("", response_model=CreatePatientResponse, tags=["Patients"])
def create_patient(
    payload: CreatePatientRequest,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    requester_id = get_user_id_as_int(current_user)

    target_doctor_id: int | None = None
    if current_user.role == "doctor":
        target_doctor_id = requester_id
        membership = get_active_doctor_membership(db, target_doctor_id, clinic_id)
        if not membership:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Doctor is not an active member of the current clinic",
            )

    normalized_phone = _normalize_uz_phone(payload.phone) if payload.phone else None

    user = None
    if normalized_phone:
        user = db.query(User).filter(User.phone_hash == hash_field(normalized_phone)).first()
    created_new_user = False
    if user and user.role != "patient":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Provided contact is already linked to a non-patient account",
        )
    if not user:
        user = User(
            phone=normalized_phone,
            full_name=payload.full_name,
            role="patient",
            hashed_password="!PENDING_REGISTRATION",
            is_active=True,
            phone_verified=False,
        )
        db.add(user)
        db.flush()
        created_new_user = True

    created_new_enrollment = False

    def _enrollment():
        return (
            db.query(Patient)
            .filter(
                Patient.user_id == user.id,
                Patient.clinic_id == clinic_id,
            )
            .first()
        )

    patient = _enrollment()
    if not patient:
        # ONE ENROLLMENT PER ACCOUNT PER CLINIC is the database's identity
        # (uq_patients_user_clinic, v1209). Two submissions for one existing
        # account (a double submit, two doctors) both looked, found nothing and
        # inserted, splitting the chart. The insert runs in a savepoint; a
        # concurrent creator's committed enrollment makes it fail on the unique
        # key, and that enrollment is the patient.
        try:
            with db.begin_nested():
                patient = Patient(
                    user_id=user.id,
                    clinic_id=clinic_id,
                    enrollment_status="active",
                    diagnosis=payload.diagnosis,
                )
                db.add(patient)
                db.flush()
            created_new_enrollment = True
        except IntegrityError:
            patient = _enrollment()
            if patient is None:
                raise
    if not created_new_enrollment:
        # An account's name and phone are its own: this form never rewrites them,
        # and a patient already active here is found in the list, not taken over.
        if patient.enrollment_status == "active":
            # The patient's own doctor may still re-send a pending account's
            # setup link; the answer stays "already registered".
            if (
                normalized_phone
                and user.hashed_password == "!PENDING_REGISTRATION"
                and target_doctor_id is not None
                and db.query(DoctorPatient)
                .filter(
                    active_assignment_filter(
                        doctor_id=target_doctor_id, patient_id=patient.id, clinic_id=clinic_id
                    )
                )
                .first()
            ):
                _send_setup_sms(db, user, normalized_phone)
            raise AppException.conflict(MessageKey.PATIENT_ALREADY_REGISTERED)
        patient.enrollment_status = "active"
        patient.discharged_at = None
        if payload.diagnosis is not None:
            patient.diagnosis = payload.diagnosis

    assigned_doctor_id = None
    if target_doctor_id is not None:
        assigned_doctor_id = target_doctor_id
        existing_assignment = (
            db.query(DoctorPatient)
            .filter(
                active_assignment_filter(
                    doctor_id=target_doctor_id, patient_id=patient.id, clinic_id=clinic_id
                ),
            )
            .first()
        )
        if not existing_assignment:
            db.add(
                DoctorPatient(
                    doctor_id=target_doctor_id,
                    patient_id=patient.id,
                    clinic_id=clinic_id,
                    role="primary",
                    assigned_by_user_id=requester_id,
                )
            )

    db.commit()

    # Send a one-time password-setup link if the user has no password yet.
    # Covers both newly created accounts and pre-existing ones still pending setup.
    sms_dispatched = False
    # A phone-less chart is valid (for example, an inpatient whose source
    # record explicitly says no contact number). It cannot receive an account
    # setup SMS, so only create a setup token when delivery is possible.
    needs_setup = bool(normalized_phone) and (
        created_new_user or user.hashed_password == "!PENDING_REGISTRATION"
    )
    if needs_setup:
        _send_setup_sms(db, user, normalized_phone)
        sms_dispatched = True

    return {
        "status": "created",
        "patient_id": patient.id,
        "user_id": user.id,
        "assigned_doctor_id": assigned_doctor_id,
        "created_new_user": created_new_user,
        "created_new_enrollment": created_new_enrollment,
        "sms_dispatched": sms_dispatched,
    }


@router.get("/{patient_id:int}", response_model=PatientResponse, tags=["Patients"])
def get_patient_by_id(
    patient_id: int,
    request: Request,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    _ensure_doctor_or_admin_access_to_patient(db, current_user, patient_id, clinic_id)
    patient = _get_patient_or_404(db, patient_id, clinic_id)
    # Tamper-evident PHI access trail: a clinician viewing a patient record is
    # a PHI read and must be reconstructible (who/whom/when).
    record_phi_read(
        db, actor=current_user, patient_id=patient_id, resource="patient", request=request
    )
    return _build_patient_me_response(db=db, patient=patient, clinic_id=clinic_id)


@router.put("/{patient_id:int}", response_model=PatientResponse, tags=["Patients"])
def update_patient_by_id_put(
    patient_id: int,
    payload: PatientPutRequest,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    _ensure_doctor_or_admin_access_to_patient(db, current_user, patient_id, clinic_id)
    patient = _get_patient_or_404(db, patient_id, clinic_id)

    normalized_phone = _normalize_uz_phone(payload.phone)
    patient.diagnosis = payload.diagnosis
    if payload.primary_language is not None:
        patient.primary_language = payload.primary_language

    user = patient.user
    if user is None and patient.user_id:
        user = db.query(User).filter(User.id == patient.user_id).first()
    if user:
        user.full_name = payload.name
        user.phone = normalized_phone

    db.commit()
    db.refresh(patient)
    return _build_patient_me_response(db=db, patient=patient, clinic_id=clinic_id)


@router.patch("/{patient_id:int}", response_model=PatientResponse, tags=["Patients"])
def update_patient_by_id_patch(
    patient_id: int,
    payload: PatientPatchRequest,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    _ensure_doctor_or_admin_access_to_patient(db, current_user, patient_id, clinic_id)
    patient = _get_patient_or_404(db, patient_id, clinic_id)

    normalized_phone = _normalize_uz_phone(payload.phone) if payload.phone is not None else None
    if payload.diagnosis is not None:
        patient.diagnosis = payload.diagnosis
    if payload.primary_language is not None:
        patient.primary_language = payload.primary_language

    user = patient.user
    if user is None and patient.user_id:
        user = db.query(User).filter(User.id == patient.user_id).first()
    if user:
        if payload.name is not None:
            user.full_name = payload.name
        if normalized_phone is not None:
            user.phone = normalized_phone

    db.commit()
    db.refresh(patient)
    return _build_patient_me_response(db=db, patient=patient, clinic_id=clinic_id)


@router.delete("/{patient_id:int}", response_model=PatientDeleteResponse, tags=["Patients"])
def delete_patient_by_id(
    patient_id: int,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    _ensure_doctor_or_admin_access_to_patient(db, current_user, patient_id, clinic_id)
    patient = _get_patient_or_404(db, patient_id, clinic_id)

    now = datetime.now(timezone.utc)
    patient.enrollment_status = "discharged"
    patient.discharged_at = patient.discharged_at or now

    active_assignments = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(patient_id=patient.id, clinic_id=clinic_id),
        )
        .all()
    )
    for assignment in active_assignments:
        assignment.status = "completed"
        assignment.episode_ended_at = assignment.episode_ended_at or now
        assignment.ended_reason = assignment.ended_reason or "patient_soft_deleted"

    if patient.user_id:
        other_active_enrollment = (
            db.query(Patient)
            .filter(
                Patient.user_id == patient.user_id,
                Patient.id != patient.id,
                Patient.enrollment_status == "active",
            )
            .first()
        )
        if other_active_enrollment is None:
            user = db.query(User).filter(User.id == patient.user_id).first()
            if user:
                user.is_active = False

    db.commit()
    return PatientDeleteResponse(status="deleted", patient_id=patient.id, soft_deleted=True)
