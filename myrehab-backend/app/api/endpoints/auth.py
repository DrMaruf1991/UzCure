import logging
import os
import hashlib
import hmac
import secrets
import uuid

logger = logging.getLogger(__name__)
from datetime import datetime, timezone, timedelta
from typing import Optional, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_token_from_request
from app.api.deps.tenant import (
    build_user_clinic_access_context,
    get_active_caregiver_link,
    get_active_doctor_membership,
    get_active_patient_enrollment,
    resolve_clinic,
)
from app.core.exception_handler import AppException
from app.core.messages import get_message, MessageKey
from app.core.config import settings
from app.core.language_utils import STORABLE_LANGUAGE_CODES
from app.core.otp_service import otp_service
from app.core.rate_limit import limiter
from app.core.refresh_retry import make_refresh_retry_receipt, recover_refresh_retry
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_refresh_token,
    decode_token,
    get_password_hash,
    parse_positive_int_claim,
    sha256_hex,
    verify_password,
)
from app.core.encryption import hash_field
from app.core.auth_cookies import (
    clear_auth_cookies,
    issue_csrf_token,
    set_access_cookie,
    set_refresh_cookie,
    reuse_or_issue_csrf_token,
)
from app.db.database import get_db
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.caregiver import CaregiverLink
from app.models.nurse_visit import NurseVisit
from app.models.patient import Patient
from app.models.pending_registration import PendingRegistration
from app.models.password_reset_token import PasswordResetToken
from app.models.user import User
from app.models.user_session import UserSession
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    ResendOTPRequest,
    RefreshTokenRequest,
    RegisterRequest,
    RegisterVerifyRequest,
    ResetPasswordRequest,
    TokenResponse,
    WorkspaceSessionResponse,
    VerifyPasswordResetOTPRequest,
    WorkspaceAccessRequest,
)
from app.schemas.common import LogoutResponse
from app.schemas.responses import (
    OtpSentResponse,
    PasswordResetVerifiedResponse,
    RegisterInitResponse,
    StatusResponse,
)
from app.schemas.responses import (
    AuthMeResponse,
    AuthMeUpdateRequest,
    AuthSessionContextResponse,
    AuthSessionsResponse,
)
from app.services.admin_audit import record_auth_event
from app.services.sms_async import create_sms_job, queue_sms_after_commit
from app.services.sms_service import sms_service
from app.services.temporary_password import (
    clear_temporary_password,
    revoke_all_sessions,
    temporary_password_expired,
)

router = APIRouter()

REGISTRATION_OTP_TTL_SECONDS = 300
REGISTRATION_OTP_MAX_ATTEMPTS = 5
REGISTRATION_OTP_TTL = timedelta(seconds=REGISTRATION_OTP_TTL_SECONDS)
FORGOT_PASSWORD_GENERIC_MESSAGE = "If the phone exists, OTP has been sent"
RESET_PASSWORD_INVALID_OTP_MESSAGE = "Invalid or expired OTP"
RESET_PASSWORD_INVALID_TOKEN_MESSAGE = "Invalid or expired password reset token"
PASSWORD_RESET_TOKEN_TTL_SECONDS = 10 * 60

_WORKSPACE_ROLE_CONFIG = {
    "system_admin": ("WORKSPACE_ACCESS_SYSTEM_ADMIN_PHONE", "admin"),
    "doctor": ("WORKSPACE_ACCESS_DOCTOR_PHONE", "doctor"),
    "gp": ("WORKSPACE_ACCESS_GP_PHONE", "gp"),
    "clinic_admin": ("WORKSPACE_ACCESS_CLINIC_ADMIN_PHONE", "clinic_admin"),
    "nurse": ("WORKSPACE_ACCESS_NURSE_PHONE", "nurse"),
    "patient": ("WORKSPACE_ACCESS_PATIENT_PHONE", "patient"),
    "caregiver": ("WORKSPACE_ACCESS_CAREGIVER_PHONE", "caregiver"),
}

# Privileged accounts remain blocked except the explicitly enabled staging
# system_admin selection. Other role mappings can never issue admin sessions.
_ROLES_NEVER_ISSUED_WITHOUT_CREDENTIALS: frozenset[str] = frozenset({"admin"})


def _should_echo_otp_in_response() -> bool:
    # Explicit opt-in: echoing is OFF unless OTP_ECHO_ENABLED=true is set
    # AND the environment is not "production". This prevents a missing/flipped
    # SMS_ENABLED env var from ever leaking OTPs in production.
    # Also: when SMS delivery is actually enabled, never echo — the real OTP
    # goes out via SMS and must not be exposed in the HTTP response.
    sms_enabled_raw = os.getenv("SMS_ENABLED", "").strip().lower()
    if sms_enabled_raw in {"1", "true", "yes", "on"}:
        return False
    if not settings.OTP_ECHO_ENABLED:
        return False
    from app.core.deployment_class import real_deployment

    # S1: a staging or production process (or one that declares no class) never echoes.
    if real_deployment():
        return False
    logger.warning("SECURITY: OTP echoing is enabled - this must NEVER run on a real deployment")
    return True


def _build_otp_sent_response(message: str, method: str, code: Optional[str]) -> dict:
    response = {
        "status": "sent",
        "message": message,
        "method": method,
        "expires_in": 300,
    }
    if _should_echo_otp_in_response() and code is not None:
        response["otp_code"] = code
    return response


def _build_register_init_response(registration_id: str, otp_code: str) -> dict:
    response = {
        "status": "otp_sent",
        "registration_id": registration_id,
        "expires_in": REGISTRATION_OTP_TTL_SECONDS,
        "message": "Verification code sent",
    }
    if _should_echo_otp_in_response() and otp_code is not None:
        response["otp_code"] = otp_code
    return response


async def _send_password_reset_otp(db: Session, normalized_phone: str) -> tuple[str, Optional[int]]:
    otp_code = otp_service.generate_otp()
    try:
        # store_otp writes the OTP row through its own session.
        await run_in_threadpool(otp_service.store_otp, normalized_phone, otp_code)
    except RuntimeError:
        logger.exception("Password reset OTP storage failed")
        raise HTTPException(status_code=503, detail="OTP service unavailable")

    if settings.SMS_ASYNC_ENABLED:
        # SECURITY: Pass OTP via template_params, cleared after send
        sms_job = await run_in_threadpool(
            create_sms_job,
            db,
            phone=normalized_phone,
            template_name="reset_password_otp",
            template_params={"otp": otp_code},
            dedupe_key=f"reset_password_otp:{normalized_phone}:{otp_code}",
        )
        return otp_code, sms_job.id

    delivery = await sms_service.send_reset_password_otp(normalized_phone, otp_code)
    if not delivery.get("success"):
        raise HTTPException(status_code=503, detail="OTP delivery failed")
    return otp_code, None


def _normalize_uz_phone(raw_phone: str) -> str:
    cleaned = otp_service.clean_phone(raw_phone)
    return "+998" + cleaned[-9:]


def _build_auth_context(db: Session, user: User, clinic: Clinic) -> dict:
    return build_user_clinic_access_context(
        db=db,
        user=user,
        clinic=clinic,
        require_access=False,
    )


def _resolve_login_clinic(db: Session, user: User, requested_clinic: Clinic) -> Clinic:
    if user.role == "admin":
        return requested_clinic

    if user.role == "patient":
        if get_active_patient_enrollment(db, user.id, requested_clinic.id):
            return requested_clinic

        enrollment = (
            db.query(Patient)
            .filter(Patient.user_id == user.id, Patient.enrollment_status == "active")
            .order_by(Patient.enrolled_at.desc(), Patient.id.desc())
            .first()
        )
        if not enrollment:
            return requested_clinic

        fallback = (
            db.query(Clinic)
            .filter(Clinic.id == enrollment.clinic_id, Clinic.is_active.is_(True))
            .first()
        )
        return fallback or requested_clinic

    if user.role in ("doctor", "clinic_admin"):
        if get_active_doctor_membership(db, user.id, requested_clinic.id):
            return requested_clinic

        membership = (
            db.query(DoctorClinicMembership)
            .filter(
                DoctorClinicMembership.doctor_user_id == user.id,
                DoctorClinicMembership.status == "active",
            )
            .order_by(
                DoctorClinicMembership.is_primary_membership.desc(),
                DoctorClinicMembership.joined_at.desc(),
                DoctorClinicMembership.id.desc(),
            )
            .first()
        )
        if not membership:
            return requested_clinic

        fallback = (
            db.query(Clinic)
            .filter(Clinic.id == membership.clinic_id, Clinic.is_active.is_(True))
            .first()
        )
        return fallback or requested_clinic

    if user.role == "nurse":
        # Mirrors the nurse branch of build_user_clinic_access_context: a nurse
        # belongs where her open visits are (NurseVisit has no clinic_id; the
        # boundary is the visited patient's clinic). Without this fallback a
        # nurse whose work is outside the requested/default clinic gets a
        # session in a clinic she has no access to, which the tenant-membership
        # flag then rightly 403s on every clinic-scoped request.
        open_visit = NurseVisit.status.in_(("scheduled", "in_progress"))
        in_requested = (
            db.query(NurseVisit.id)
            .join(Patient, Patient.id == NurseVisit.patient_id)
            .filter(
                NurseVisit.assigned_nurse_user_id == user.id,
                open_visit,
                Patient.clinic_id == requested_clinic.id,
                Patient.enrollment_status == "active",
            )
            .first()
        )
        if in_requested:
            return requested_clinic
        visit_clinic_id = (
            db.query(Patient.clinic_id)
            .join(NurseVisit, NurseVisit.patient_id == Patient.id)
            .filter(
                NurseVisit.assigned_nurse_user_id == user.id,
                open_visit,
                Patient.enrollment_status == "active",
            )
            .order_by(NurseVisit.scheduled_date.desc(), NurseVisit.id.desc())
            .limit(1)
            .scalar()
        )
        if visit_clinic_id is None:
            return requested_clinic
        fallback = (
            db.query(Clinic)
            .filter(Clinic.id == visit_clinic_id, Clinic.is_active.is_(True))
            .first()
        )
        return fallback or requested_clinic

    if user.role == "caregiver":
        # Same rule through caregiver_link (get_active_caregiver_link
        # semantics): the caregiver's clinic is the linked patient's clinic.
        if get_active_caregiver_link(db, user.id, requested_clinic.id):
            return requested_clinic
        link_clinic_id = (
            db.query(Patient.clinic_id)
            .join(CaregiverLink, CaregiverLink.patient_id == Patient.id)
            .filter(
                CaregiverLink.caregiver_user_id == user.id,
                CaregiverLink.is_active.is_(True),
                Patient.enrollment_status == "active",
            )
            .order_by(CaregiverLink.accepted_at.desc(), CaregiverLink.id.desc())
            .limit(1)
            .scalar()
        )
        if link_clinic_id is None:
            return requested_clinic
        fallback = (
            db.query(Clinic).filter(Clinic.id == link_clinic_id, Clinic.is_active.is_(True)).first()
        )
        return fallback or requested_clinic

    return requested_clinic


def _build_token_response(
    request: Request,
    db: Session,
    user: User,
    clinic: Clinic,
    access_context: dict,
    device_label: str,
    response: Optional[Response] = None,  # Optional Response for cookie setting
    workspace_read_only: bool = False,
    allow_refresh: bool = True,
    workspace_session: bool = False,
) -> dict:
    has_access = bool(access_context.get("has_access", False))
    # Only super-admin (role="admin") legitimately spans clinics. A clinic_admin
    # must NOT get a clinic stamped unless they actually administer it
    # (has_access). Stamping any requested clinic let a clinic_admin send
    # X-Clinic-Slug for a victim clinic and obtain a token bound to it →
    # cross-tenant PHI breach. Matches the refresh path (see below).
    clinic_for_token = clinic.id if (has_access or user.role == "admin") else None

    # For doctors, read actual is_verified from DB
    _is_verified = False
    if user.role == "doctor":
        from app.models.doctor import Doctor as _DoctorModel

        _doc = db.query(_DoctorModel).filter(_DoctorModel.user_id == user.id).first()
        _is_verified = bool(_doc and _doc.is_verified)

    now = datetime.now(timezone.utc)
    sess = UserSession(
        user_id=user.id,
        token_hash="",
        device_info=device_label,
        ip_address=request.client.host if request.client else "unknown",
        is_active=True,
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=30),
        revoked_at=None,
    )
    db.add(sess)
    db.flush()

    access_token = create_access_token(
        subject=str(user.id),
        role=user.role,
        is_verified=_is_verified,
        current_clinic_id=clinic_for_token,
        sid=str(sess.id),
        workspace_read_only=workspace_read_only,
        workspace_session=workspace_session,
    )

    refresh_token = ""
    if allow_refresh:
        refresh_token, _refresh_jti, refresh_exp = create_refresh_token(
            subject=str(user.id),
            role=user.role,
            sid=str(sess.id),
            current_clinic_id=clinic_for_token,
            workspace_session=workspace_session,
            workspace_read_only=workspace_read_only,
        )
        sess.token_hash = sha256_hex(refresh_token)
        sess.expires_at = refresh_exp
    else:
        sess.token_hash = sha256_hex(access_token)
        sess.expires_at = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    sess.device_info = f"{device_label} | {request.headers.get('user-agent', 'unknown')}"
    db.commit()

    # Set httpOnly cookies + mint a fresh CSRF token if a Response is
    # available. Mobile API callers pass response=None and rely on the
    # JSON body tokens below — they handle their own storage securely.
    csrf_token = None
    if response is not None:
        set_access_cookie(response, access_token)
        if allow_refresh:
            set_refresh_cookie(response, refresh_token)
        csrf_token = issue_csrf_token(response)

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user_id": user.id,
        "role": user.role,
        "current_clinic_id": clinic_for_token,
        "current_clinic_slug": clinic.slug if clinic_for_token else None,
        "phone_verified": bool(getattr(user, "phone_verified", False)),
        "workspace_read_only": workspace_read_only,
        "must_change_password": bool(getattr(user, "must_change_password", False)),
        "csrf_token": csrf_token,
    }


def _hash_registration_otp(registration_id: str, otp: str) -> str:
    payload = f"{registration_id}:{otp}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _assert_phone_is_free(db: Session, normalized_phone: str) -> None:
    phone_hash = hash_field(normalized_phone)
    if db.query(User).filter(User.phone_hash == phone_hash).first():
        raise HTTPException(
            status_code=400, detail=get_message(MessageKey.PHONE_ALREADY_REGISTERED)
        )


def _get_pending_registration(db: Session, normalized_phone: str) -> Optional[PendingRegistration]:
    phone_hash = hash_field(normalized_phone)
    return (
        db.query(PendingRegistration)
        .filter(
            PendingRegistration.phone_hash == phone_hash, PendingRegistration.is_verified.is_(False)
        )
        .first()
    )


def _upsert_pending_registration(
    db: Session,
    existing: Optional[PendingRegistration],
    registration_id: str,
    data: RegisterRequest,
    normalized_phone: str,
    otp_hash: str,
    otp_expires_at: datetime,
) -> PendingRegistration:
    if existing:
        existing.phone = normalized_phone
        existing.role = data.role
        existing.full_name = data.full_name
        existing.password_hash = get_password_hash(data.password)
        existing.otp_hash = otp_hash
        existing.otp_expires_at = otp_expires_at
        existing.attempts = 0
        existing.updated_at = datetime.now(timezone.utc)
        return existing

    pending = PendingRegistration(
        id=registration_id,
        phone=normalized_phone,
        role=data.role,
        full_name=data.full_name,
        password_hash=get_password_hash(data.password),
        otp_hash=otp_hash,
        otp_expires_at=otp_expires_at,
        attempts=0,
        is_verified=False,
    )
    db.add(pending)
    return pending


def _get_pending_for_verify(db: Session, registration_id: str) -> PendingRegistration:
    pending = (
        db.query(PendingRegistration)
        .filter(
            PendingRegistration.id == registration_id, PendingRegistration.is_verified.is_(False)
        )
        .first()
    )
    if not pending:
        raise HTTPException(status_code=404, detail="Registration session not found")
    return pending


def _validate_pending_state(pending: PendingRegistration) -> None:
    otp_expires_at = pending.otp_expires_at
    if otp_expires_at.tzinfo is None:
        otp_expires_at = otp_expires_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) > otp_expires_at:
        raise HTTPException(status_code=400, detail="OTP expired. Please restart registration")
    if pending.attempts >= REGISTRATION_OTP_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Too many OTP attempts")


def _mark_pending_attempt_failed(db: Session, pending: PendingRegistration) -> None:
    pending.attempts += 1
    pending.updated_at = datetime.now(timezone.utc)
    db.commit()


def _ensure_initial_clinic_access(db: Session, user: User, clinic: Clinic) -> None:
    if user.role == "patient":
        enrollment = (
            db.query(Patient)
            .filter(
                Patient.user_id == user.id,
                Patient.clinic_id == clinic.id,
                Patient.enrollment_status == "active",
            )
            .first()
        )
        if not enrollment:
            # Patient identity PHI (name, phone) lives on the linked User row,
            # not on Patient — passing them here raised TypeError and 500'd new
            # patient registration. Enrollment links to the user; the clinic
            # reads the name/phone through Patient.user.
            db.add(
                Patient(
                    user_id=user.id,
                    clinic_id=clinic.id,
                    enrollment_status="active",
                )
            )

    if user.role == "doctor":
        doctor_profile = db.query(Doctor).filter(Doctor.user_id == user.id).first()
        if not doctor_profile:
            db.add(Doctor(user_id=user.id))

        membership = (
            db.query(DoctorClinicMembership)
            .filter(
                DoctorClinicMembership.doctor_user_id == user.id,
                DoctorClinicMembership.clinic_id == clinic.id,
                DoctorClinicMembership.status == "active",
            )
            .first()
        )
        if not membership:
            has_primary = (
                db.query(DoctorClinicMembership)
                .filter(
                    DoctorClinicMembership.doctor_user_id == user.id,
                    DoctorClinicMembership.is_primary_membership.is_(True),
                )
                .first()
            )
            db.add(
                DoctorClinicMembership(
                    doctor_user_id=user.id,
                    clinic_id=clinic.id,
                    status="active",
                    is_primary_membership=has_primary is None,
                )
            )


@router.post(
    "/otp/resend",
    response_model=OtpSentResponse,
    response_model_exclude_none=True,
    summary="Resend OTP code",
    description="Resend a one-time password for registration verification or password reset. "
    "Rate limited to 3 requests per minute to prevent SMS abuse.",
    responses={
        429: {"description": "Rate limit exceeded"},
        503: {"description": "OTP delivery failed (SMS provider unavailable)"},
    },
)
@limiter.limit("3/minute")
async def resend_otp(
    request: Request, payload: ResendOTPRequest, db: Session = Depends(get_db)
) -> dict:
    if payload.flow == "register":
        pending = await run_in_threadpool(_get_pending_for_verify, db, payload.registration_id)
        otp_code = otp_service.generate_otp()
        otp_hash = _hash_registration_otp(pending.id, otp_code)
        pending.otp_hash = otp_hash
        pending.otp_expires_at = datetime.now(timezone.utc) + REGISTRATION_OTP_TTL
        pending.attempts = 0
        pending.updated_at = datetime.now(timezone.utc)

        sms_job_id = None
        if settings.SMS_ASYNC_ENABLED:
            # SECURITY: Pass OTP via template_params, cleared after send
            sms_job = await run_in_threadpool(
                create_sms_job,
                db,
                phone=pending.phone,
                template_name="register_otp",
                template_params={"otp": otp_code},
                dedupe_key=f"register_otp:{pending.id}:{otp_hash[:12]}",
            )
            sms_job_id = sms_job.id
        await run_in_threadpool(db.commit)

        if sms_job_id is not None:
            queue_sms_after_commit(sms_job_id)
        else:
            delivery = await sms_service.send_register_otp(pending.phone, otp_code)
            if not delivery.get("success"):
                raise HTTPException(status_code=503, detail="OTP delivery failed")

        return _build_otp_sent_response(
            message="OTP resent successfully",
            method="sms",
            code=otp_code,
        )

    normalized_phone = _normalize_uz_phone(payload.phone)
    phone_hash = hash_field(normalized_phone)
    user = await run_in_threadpool(
        lambda: db.query(User).filter(User.phone_hash == phone_hash).first()
    )
    if not user or not user.is_active:
        return _build_otp_sent_response(
            message=FORGOT_PASSWORD_GENERIC_MESSAGE,
            method="sms",
            code=None,
        )

    otp_code, sms_job_id = await _send_password_reset_otp(db, normalized_phone)
    if sms_job_id is not None:
        await run_in_threadpool(db.commit)
        queue_sms_after_commit(sms_job_id)
    return _build_otp_sent_response(
        message=FORGOT_PASSWORD_GENERIC_MESSAGE,
        method="sms",
        code=otp_code,
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    response_model_exclude_none=True,
    summary="Login with phone and password",
    description="Authenticate with phone number and password. Returns JWT access token "
    "(30 min) and refresh token. Also sets HttpOnly cookie for web browsers. "
    "Rate limited to 5 requests per minute.",
    responses={
        401: {"description": "Invalid credentials"},
        403: {"description": "Account deactivated"},
        429: {"description": "Rate limit exceeded"},
    },
)
@limiter.limit("5/minute")
def login(
    request: Request,
    response: Response,  # For setting HttpOnly cookie
    payload: LoginRequest,
    db: Session = Depends(get_db),
    clinic: Clinic = Depends(resolve_clinic),
) -> dict:
    raw_id = (payload.phone or "").strip()
    user = None
    try:
        normalized_phone = _normalize_uz_phone(raw_id)
        phone_hash = hash_field(normalized_phone)
        user = db.query(User).filter(User.phone_hash == phone_hash).first()
    except Exception:
        pass

    if (
        not user
        or not user.hashed_password
        or not verify_password(payload.password, user.hashed_password)
    ):
        # PHI-free security event: never log the phone or password. user_id only
        # when a matching account existed (aids account-takeover triage without
        # leaking which phone was tried).
        logger.warning(
            "auth_login_failed reason=invalid_credentials clinic_id=%s user_known=%s",
            getattr(clinic, "id", None),
            user is not None,
        )
        record_auth_event(
            db,
            action="login",
            user=user,
            detail="invalid_credentials",
            success=False,
            request=request,
        )
        raise HTTPException(status_code=401, detail=get_message(MessageKey.INVALID_CREDENTIALS))
    if not user.is_active:
        logger.warning("auth_login_denied reason=account_deactivated user_id=%s", user.id)
        record_auth_event(
            db,
            action="login",
            user=user,
            detail="account_deactivated",
            success=False,
            request=request,
        )
        raise HTTPException(status_code=403, detail=get_message(MessageKey.ACCOUNT_DEACTIVATED))

    if temporary_password_expired(user):
        record_auth_event(
            db,
            action="login",
            user=user,
            detail="temp_password_expired",
            success=False,
            request=request,
        )
        raise AppException.unauthorized(MessageKey.TEMP_PASSWORD_EXPIRED)

    login_clinic = _resolve_login_clinic(db, user, clinic)
    access_context = _build_auth_context(db, user, login_clinic)
    logger.info(
        "auth_login_success user_id=%s clinic_id=%s",
        user.id,
        getattr(login_clinic, "id", None),
    )
    record_auth_event(
        db,
        action="login",
        user=user,
        detail=f"clinic_id={getattr(login_clinic, 'id', None)}",
        success=True,
        request=request,
    )
    return _session_body_for_this_service(
        request,
        _build_token_response(
            request, db, user, login_clinic, access_context, device_label="password", response=response
        ),
    )


@router.post(
    "/workspace-access",
    response_model=WorkspaceSessionResponse,
    response_model_exclude_none=True,
    summary="Open an approved reviewer workspace",
    description=(
        "Signs in one deployment-allowlisted account and returns an ordinary "
        "session, so a reviewer exercises the product exactly as a real user "
        "does. No credential is accepted or exposed."
    ),
    responses={
        404: {"description": "Workspace access is disabled"},
        429: {"description": "Rate limit exceeded"},
        503: {"description": "Workspace account is unavailable or misconfigured"},
    },
)
@limiter.limit("20/minute")
def workspace_access(
    request: Request,
    response: Response,
    payload: WorkspaceAccessRequest,
    db: Session = Depends(get_db),
    clinic: Clinic = Depends(resolve_clinic),
) -> dict:
    if not settings.WORKSPACE_ACCESS_ENABLED:
        raise HTTPException(status_code=404, detail="Workspace access is unavailable")

    from app.core.workspace_access import staging_system_admin_access_enabled

    staging_admin = payload.role == "system_admin" and staging_system_admin_access_enabled(request.url.hostname)
    if payload.role == "system_admin" and not staging_admin:
        raise HTTPException(status_code=404, detail="Workspace access is unavailable")

    setting_name, expected_role = _WORKSPACE_ROLE_CONFIG[payload.role]
    configured_phone = str(getattr(settings, setting_name, "") or "").strip()
    if not configured_phone:
        logger.error(
            "auth_workspace_access_unavailable reason=missing_mapping role=%s", payload.role
        )
        raise HTTPException(status_code=503, detail="Workspace access is unavailable")

    try:
        normalized_phone = _normalize_uz_phone(configured_phone)
        user = db.query(User).filter(User.phone_hash == hash_field(normalized_phone)).first()
    except Exception:
        user = None

    if user is not None and user.role in _ROLES_NEVER_ISSUED_WITHOUT_CREDENTIALS and not staging_admin:
        logger.error("auth_workspace_access_refused reason=privileged_role role=%s", payload.role)
        record_auth_event(
            db,
            action="workspace_access",
            user=user,
            detail=f"refused privileged role={payload.role}",
            success=False,
            request=request,
        )
        raise HTTPException(status_code=503, detail="Workspace access is unavailable")

    if not user or not user.is_active or user.role != expected_role:
        logger.error(
            "auth_workspace_access_unavailable role=%s account_found=%s role_match=%s",
            payload.role,
            user is not None,
            bool(user and user.role == expected_role),
        )
        record_auth_event(
            db,
            action="workspace_access",
            user=user,
            detail=f"unavailable role={payload.role}",
            success=False,
            request=request,
        )
        raise HTTPException(status_code=503, detail="Workspace access is unavailable")

    login_clinic = _resolve_login_clinic(db, user, clinic)
    access_context = _build_auth_context(db, user, login_clinic)
    if not access_context.get("has_access", False):
        record_auth_event(
            db,
            action="workspace_access",
            user=user,
            detail=f"unavailable clinic_context role={payload.role}",
            success=False,
            request=request,
        )
        raise HTTPException(status_code=503, detail="Workspace access is unavailable")
    record_auth_event(
        db,
        action="workspace_access",
        user=user,
        detail=f"full_access role={payload.role} clinic_id={getattr(login_clinic, 'id', None)}",
        success=True,
        request=request,
    )
    logger.info(
        "auth_workspace_access_success user_id=%s role=%s clinic_id=%s",
        user.id,
        payload.role,
        getattr(login_clinic, "id", None),
    )
    # These seven accounts are real users in the real clinic, and the reviewers
    # who open them — clinicians, domain experts, investors — have to exercise
    # the product the way it actually behaves: generate a rehabilitation plan,
    # approve it, chart a visit, work an inbox. A read-only session could not do
    # any of that, so it demonstrated a different product from the one shipping.
    #
    # So the session is an ordinary one. No `workspace_read_only` claim is
    # minted, which means WorkspaceReadOnlyMiddleware never sees one and every
    # route behaves for these users exactly as it does for a password login —
    # one code path for everybody, rather than a reviewer-only variant that
    # nobody would notice going stale.
    #
    # Refreshable for the same reason: access tokens are intentionally bounded, and a
    # non-refreshable session ended mid-demonstration with a sign-out nobody
    # asked for.
    #
    # What still holds the door: WORKSPACE_ACCESS_ENABLED gates the endpoint
    # entirely (404 when off), the rate limit above caps attempts per IP, only
    # the seven deployment-configured phone numbers resolve to an account, and
    # every open is written to the auth event log with its role and clinic. The
    # endpoint itself takes no credential — that is a deliberate, temporary
    # property of the review period, to be removed before general availability.
    session = _build_token_response(
        request,
        db,
        user,
        login_clinic,
        access_context,
        device_label=f"workspace:{payload.role}",
        response=response,
        # Carries the clinic resolved and access-checked just above, so the
        # request layer trusts it over the API host's default clinic.
        workspace_session=True,
    )
    # The session is carried by the HttpOnly cookies set above; the body never
    # repeats a bearer credential (invariant: no access/refresh token in JSON).
    return _cookie_session_body(session)


def _cookie_session_body(session: dict) -> dict:
    body = {k: v for k, v in session.items() if k not in ("access_token", "refresh_token")}
    body["token_type"] = "cookie"
    return body


def _session_body_for_this_service(request: Request, session: dict) -> dict:
    """W-11: the web service never repeats a bearer token in a JSON body.

    /auth/login, /auth/register/verify and /auth/refresh set the access and refresh
    tokens as HttpOnly cookies AND echoed both in the body, so any script that could
    read the response (an XSS payload, a browser extension, a logging proxy) held the
    credentials HttpOnly exists to hide. 85921970 stripped /auth/workspace-access only.
    The web reads role, clinic, csrf_token and must_change_password from these
    answers (sign-in-card.tsx, lib/api.ts). The mobile service, a separate application
    whose clients store the body tokens themselves, does not mark itself cookie-only
    and keeps them.
    """
    app = (getattr(request, "scope", None) or {}).get("app")
    if app is not None and getattr(app.state, "cookie_session_only", False):
        return _cookie_session_body(session)
    return session


@router.post(
    "/register",
    response_model=RegisterInitResponse,
    response_model_exclude_none=True,
    summary="Start registration (Step 1)",
    description="Initiate phone-based registration. Sends an OTP to the provided phone number. "
    "Use /register/verify with the registration_id and OTP to complete. "
    "Rate limited to 3 requests per minute.",
    responses={
        400: {"description": "Phone already registered"},
        429: {"description": "Rate limit exceeded"},
        503: {"description": "OTP delivery failed"},
    },
)
@limiter.limit("3/minute")
async def register(
    request: Request, payload: RegisterRequest, db: Session = Depends(get_db)
) -> dict:
    normalized_phone = _normalize_uz_phone(payload.phone)
    await run_in_threadpool(_assert_phone_is_free, db, normalized_phone)

    existing = await run_in_threadpool(_get_pending_registration, db, normalized_phone)
    registration_id = existing.id if existing else str(uuid.uuid4())
    otp_code = otp_service.generate_otp()
    otp_hash = _hash_registration_otp(registration_id, otp_code)
    otp_expires_at = datetime.now(timezone.utc) + REGISTRATION_OTP_TTL

    await run_in_threadpool(
        _upsert_pending_registration,
        db,
        existing,
        registration_id,
        payload,
        normalized_phone,
        otp_hash,
        otp_expires_at,
    )
    sms_job_id = None
    if settings.SMS_ASYNC_ENABLED:
        # SECURITY: Pass OTP via template_params, cleared after send
        sms_job = await run_in_threadpool(
            create_sms_job,
            db,
            phone=normalized_phone,
            template_name="register_otp",
            template_params={"otp": otp_code},
            dedupe_key=f"register_otp:{registration_id}:{otp_hash[:12]}",
        )
        sms_job_id = sms_job.id
    await run_in_threadpool(db.commit)

    if sms_job_id is not None:
        queue_sms_after_commit(sms_job_id)
    else:
        delivery = await sms_service.send_register_otp(normalized_phone, otp_code)
        if not delivery.get("success"):
            raise HTTPException(status_code=503, detail="OTP delivery failed")

    return _build_register_init_response(registration_id=registration_id, otp_code=otp_code)


@router.post(
    "/register/verify",
    response_model=TokenResponse,
    response_model_exclude_none=True,
    summary="Verify registration OTP (Step 2)",
    description="Complete registration by verifying the OTP sent during /register. "
    "Creates the user account and returns JWT tokens for immediate login. "
    "Rate limited to 5 requests per minute.",
    responses={
        400: {"description": "Invalid or expired OTP, or phone already registered"},
        404: {"description": "Registration session not found"},
        429: {"description": "Too many OTP attempts"},
    },
)
@limiter.limit("5/minute")
def register_verify(
    request: Request,
    response: Response,  # For setting HttpOnly cookie
    payload: RegisterVerifyRequest,
    db: Session = Depends(get_db),
    clinic: Clinic = Depends(resolve_clinic),
) -> dict:
    pending = _get_pending_for_verify(db, payload.registration_id)
    _validate_pending_state(pending)

    if not hmac.compare_digest(
        pending.otp_hash or "", _hash_registration_otp(pending.id, payload.otp)
    ):
        _mark_pending_attempt_failed(db, pending)
        raise HTTPException(status_code=400, detail="Invalid OTP")

    _assert_phone_is_free(db, pending.phone)
    user = User(
        phone=pending.phone,
        hashed_password=pending.password_hash,
        role=pending.role,
        full_name=pending.full_name,
        is_active=True,
        phone_verified=True,
    )
    db.add(user)
    db.flush()

    _ensure_initial_clinic_access(db, user, clinic)
    pending.is_verified = True
    pending.verified_at = datetime.now(timezone.utc)
    pending.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)

    login_clinic = _resolve_login_clinic(db, user, clinic)
    access_context = _build_auth_context(db, user, login_clinic)
    return _session_body_for_this_service(
        request,
        _build_token_response(
            request, db, user, login_clinic, access_context, device_label="register", response=response
        ),
    )


@router.post(
    "/password/forgot",
    response_model=OtpSentResponse,
    response_model_exclude_none=True,
    summary="Request password reset OTP",
    description="Send a one-time password to the phone number for password reset. "
    "Returns a generic message regardless of whether the phone exists (prevents enumeration). "
    "Rate limited to 3 requests per minute.",
    responses={429: {"description": "Rate limit exceeded"}},
)
@limiter.limit("3/minute")
async def forgot_password(
    request: Request, payload: ForgotPasswordRequest, db: Session = Depends(get_db)
) -> dict:
    normalized_phone = _normalize_uz_phone(payload.phone)
    phone_hash = hash_field(normalized_phone)
    user = await run_in_threadpool(
        lambda: db.query(User).filter(User.phone_hash == phone_hash).first()
    )

    if not user or not user.is_active:
        return _build_otp_sent_response(
            message=FORGOT_PASSWORD_GENERIC_MESSAGE,
            method="sms",
            code=None,
        )

    otp_code, sms_job_id = await _send_password_reset_otp(db, normalized_phone)
    if sms_job_id is not None:
        await run_in_threadpool(db.commit)
        queue_sms_after_commit(sms_job_id)
    return _build_otp_sent_response(
        message=FORGOT_PASSWORD_GENERIC_MESSAGE,
        method="sms",
        code=otp_code,
    )


@router.post(
    "/password/verify",
    response_model=PasswordResetVerifiedResponse,
    summary="Verify password reset OTP",
    description="Verify the OTP from /password/forgot and issue a short-lived, "
    "single-use proof for /password/reset.",
    responses={
        400: {"description": "Invalid or expired OTP"},
        429: {"description": "Rate limit exceeded"},
    },
)
@limiter.limit("5/minute")
def verify_password_reset_otp(
    request: Request,
    payload: VerifyPasswordResetOTPRequest,
    db: Session = Depends(get_db),
) -> dict:
    normalized_phone = _normalize_uz_phone(payload.phone)
    success, _message = otp_service.verify_otp(normalized_phone, payload.otp)
    if not success:
        raise HTTPException(status_code=400, detail=RESET_PASSWORD_INVALID_OTP_MESSAGE)

    phone_hash = hash_field(normalized_phone)
    user = db.query(User).filter(User.phone_hash == phone_hash).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail=RESET_PASSWORD_INVALID_OTP_MESSAGE)

    now = datetime.now(timezone.utc)
    db.query(PasswordResetToken).filter(
        PasswordResetToken.user_id == user.id,
        PasswordResetToken.used_at.is_(None),
    ).update({PasswordResetToken.used_at: now}, synchronize_session=False)

    reset_token = secrets.token_urlsafe(32)
    db.add(
        PasswordResetToken(
            token_hash=sha256_hex(reset_token),
            user_id=user.id,
            created_at=now,
            expires_at=now + timedelta(seconds=PASSWORD_RESET_TOKEN_TTL_SECONDS),
            used_at=None,
        )
    )
    db.commit()
    return {
        "status": "verified",
        "reset_token": reset_token,
        "expires_in": PASSWORD_RESET_TOKEN_TTL_SECONDS,
    }


@router.post(
    "/password/reset",
    response_model=StatusResponse,
    summary="Set a new password with a verified reset proof",
    description="Exchange the one-time proof from /password/verify for a new password. "
    "Invalidates all existing sessions and refresh tokens for the user.",
    responses={
        400: {"description": "Invalid, expired, or already-used reset proof"},
        429: {"description": "Rate limit exceeded"},
    },
)
@limiter.limit("5/minute")
def reset_password(
    request: Request, payload: ResetPasswordRequest, db: Session = Depends(get_db)
) -> dict:
    now = datetime.now(timezone.utc)
    proof = (
        db.query(PasswordResetToken)
        .filter(PasswordResetToken.token_hash == sha256_hex(payload.reset_token))
        .with_for_update()
        .first()
    )
    if not proof or proof.used_at is not None:
        raise HTTPException(status_code=400, detail=RESET_PASSWORD_INVALID_TOKEN_MESSAGE)

    expires_at = proof.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if now > expires_at:
        raise HTTPException(status_code=400, detail=RESET_PASSWORD_INVALID_TOKEN_MESSAGE)

    user = db.query(User).filter(User.id == proof.user_id).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail=RESET_PASSWORD_INVALID_TOKEN_MESSAGE)

    user.hashed_password = get_password_hash(payload.new_password)
    clear_temporary_password(user)
    user.updated_at = now
    user.refresh_token_hash = None
    user.refresh_token_jti = None
    user.refresh_token_expires_at = None
    db.query(UserSession).filter(
        UserSession.user_id == user.id,
        UserSession.revoked_at.is_(None),
        UserSession.is_active.is_(True),
    ).update(
        {
            UserSession.is_active: False,
            UserSession.revoked_at: now,
        },
        synchronize_session=False,
    )
    proof.used_at = now
    db.commit()

    return {"status": "ok", "message": "Password reset successful"}


@router.post(
    "/refresh",
    response_model=TokenResponse,
    response_model_exclude_none=True,
    summary="Refresh access token",
    description="Exchange a valid refresh token for a new access token and rotated refresh token. "
    "An immediate browser retry can recover the same rotation with matching CSRF proof. "
    "Other reuse revokes the session.",
    responses={
        400: {"description": "Missing refresh token"},
        401: {"description": "Invalid, expired, or reused refresh token"},
        403: {"description": "Account deactivated"},
        429: {"description": "Rate limit exceeded"},
    },
)
@limiter.limit("10/minute")
def refresh(
    request: Request,
    response: Response,  # For setting HttpOnly cookie
    payload: RefreshTokenRequest,
    db: Session = Depends(get_db),
    clinic: Clinic = Depends(resolve_clinic),
) -> dict:
    # Prefer the httpOnly ``mr_rt`` cookie for web clients; fall back to
    # the request body for mobile/API callers that can't store cookies.
    refresh_token_in = payload.refresh_token or request.cookies.get(settings.COOKIE_NAME_REFRESH)
    if not refresh_token_in:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.MISSING_REFRESH_TOKEN))

    decoded = decode_refresh_token(refresh_token_in)
    sid = decoded.get("sid")
    user_id = decoded.get("sub")
    if sid is None:
        raise HTTPException(status_code=401, detail=get_message(MessageKey.INVALID_REFRESH_TOKEN))

    try:
        sid_int = parse_positive_int_claim(sid)
        uid = parse_positive_int_claim(user_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail=get_message(MessageKey.INVALID_REFRESH_TOKEN))

    # Serialize every worker on the authoritative row, refreshing any ORM cache
    # after waiting for another rotation to commit.
    session = (
        db.query(UserSession)
        .filter(UserSession.id == sid_int, UserSession.user_id == uid)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if not session or session.revoked_at or not bool(session.is_active):
        raise HTTPException(status_code=401, detail=get_message(MessageKey.SESSION_EXPIRED))

    session_expires_at = session.expires_at
    if session_expires_at is not None and session_expires_at.tzinfo is None:
        session_expires_at = session_expires_at.replace(tzinfo=timezone.utc)
    if session_expires_at and datetime.now(timezone.utc) > session_expires_at:
        session.is_active = False
        session.revoked_at = datetime.now(timezone.utc)
        db.commit()
        raise HTTPException(status_code=401, detail=get_message(MessageKey.SESSION_EXPIRED))

    parent_hash = sha256_hex(refresh_token_in)
    recovered_refresh = None
    if not hmac.compare_digest(parent_hash, session.token_hash or ""):
        recovered_refresh = recover_refresh_retry(
            request,
            getattr(session, "refresh_retry_receipt", None),
            parent_hash,
            session.token_hash or "",
            uid,
            sid_int,
        )
        if recovered_refresh is None:
            session.is_active = False
            session.revoked_at = datetime.now(timezone.utc)
            session.refresh_retry_receipt = None
            db.commit()
            raise HTTPException(status_code=401, detail=get_message(MessageKey.REFRESH_TOKEN_REUSE))

    user = db.query(User).filter(User.id == uid).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=403, detail=get_message(MessageKey.ACCOUNT_DEACTIVATED))

    # Scope and session origin survive rotation; current grants are still read
    # from the DB. The request host must not silently replace a signed clinic.
    workspace_read_only = decoded.get("workspace_read_only") is True
    workspace_session = workspace_read_only or decoded.get("workspace_session") is True
    if (session.device_info or "").startswith("workspace:") and decoded.get(
        "session_context_version"
    ) != 1:
        raise HTTPException(status_code=401, detail="Workspace session must be opened again")
    signed_clinic_id = decoded.get("current_clinic_id")
    if workspace_session and signed_clinic_id is None:
        raise HTTPException(status_code=401, detail="Workspace refresh token has no clinic context")
    if signed_clinic_id is not None:
        try:
            signed_clinic_id = parse_positive_int_claim(signed_clinic_id)
        except ValueError:
            raise HTTPException(
                status_code=401, detail=get_message(MessageKey.INVALID_REFRESH_TOKEN)
            )
        if signed_clinic_id != clinic.id:
            if not workspace_session:
                raise HTTPException(
                    status_code=401,
                    detail="Token clinic context does not match the current domain clinic",
                )
            signed_clinic = (
                db.query(Clinic)
                .filter(Clinic.id == signed_clinic_id, Clinic.is_active.is_(True))
                .first()
            )
            if signed_clinic is None:
                raise HTTPException(
                    status_code=401, detail=get_message(MessageKey.INVALID_REFRESH_TOKEN)
                )
            clinic = signed_clinic
    access_context = _build_auth_context(db, user, clinic)
    if workspace_session and not access_context.get("has_access", False):
        raise HTTPException(status_code=403, detail="Workspace clinic access is no longer active")
    clinic_for_token = (
        clinic.id if bool(access_context.get("has_access", False)) or user.role == "admin" else None
    )
    _is_verified_refresh = False
    if user.role == "doctor":
        from app.models.doctor import Doctor as _DoctorModelR

        _doc_r = db.query(_DoctorModelR).filter(_DoctorModelR.user_id == uid).first()
        _is_verified_refresh = bool(_doc_r and _doc_r.is_verified)
    access_token = create_access_token(
        subject=str(uid),
        role=user.role,
        is_verified=_is_verified_refresh,
        current_clinic_id=clinic_for_token,
        sid=str(session.id),
        workspace_session=workspace_session,
        workspace_read_only=workspace_read_only,
    )
    if recovered_refresh is None:
        refresh_token, _jti, refresh_exp = create_refresh_token(
            subject=str(uid),
            role=user.role,
            sid=str(session.id),
            current_clinic_id=clinic_for_token,
            workspace_session=workspace_session,
            workspace_read_only=workspace_read_only,
        )
        session.refresh_retry_receipt = make_refresh_retry_receipt(
            request, parent_hash, refresh_token
        )
        session.token_hash = sha256_hex(refresh_token)
        session.expires_at = refresh_exp
        session.is_active = True
    else:
        refresh_token = recovered_refresh
    db.commit()

    # Refresh must not invalidate the CSRF proof cached by other browser tabs.
    set_access_cookie(response, access_token)
    set_refresh_cookie(response, refresh_token)
    csrf_token = reuse_or_issue_csrf_token(request, response)

    return _session_body_for_this_service(request, {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user_id": uid,
        "role": user.role,
        "current_clinic_id": clinic_for_token,
        "current_clinic_slug": clinic.slug if clinic_for_token else None,
        "phone_verified": bool(getattr(user, "phone_verified", False)),
        "workspace_read_only": workspace_read_only,
        "must_change_password": bool(getattr(user, "must_change_password", False)),
        "csrf_token": csrf_token,
    })


def _compute_onboarding_completed(
    db: Session,
    user: User,
    has_clinic_access: bool,
) -> bool:
    """Determine whether the user has completed profile onboarding.

    Replaces the legacy ``/auth/complete-onboarding`` endpoint: the same
    completion criteria are now derived from the user's current profile
    state so that profile-update endpoints (patient PATCH /me, doctor
    PUT /me/profile, clinic-admin updates) implicitly finish onboarding
    once the minimum information is on file.
    """
    if not user.full_name or not user.full_name.strip():
        return False
    if not user.phone:
        return False

    role = (user.role or "").lower()
    if role == "admin":
        return True

    if role == "doctor":
        # Doctor onboarding = profile + specialty + active clinic membership.
        doctor = db.query(Doctor).filter(Doctor.user_id == user.id).first()
        if not doctor or not (doctor.specialty or "").strip():
            return False
        return has_clinic_access

    if role == "clinic_admin":
        # Clinic admin onboarding = profile + active clinic context.
        return has_clinic_access

    if role == "patient":
        # Patient onboarding = profile + at least one active enrollment.
        enrollment_exists = (
            db.query(Patient.id)
            .filter(
                Patient.user_id == user.id,
                Patient.enrollment_status == "active",
            )
            .first()
        )
        return enrollment_exists is not None

    # Unknown roles default to incomplete to avoid accidental promotion.
    return False


@router.get(
    "/session-context",
    response_model=AuthSessionContextResponse,
    summary="Get minimal authenticated session context",
    description="Returns a PHI-free, backend-authorized identity and workspace context for server-rendered web clients.",
    responses={401: {"description": "Not authenticated"}},
)
def session_context(
    request: Request,
    response: Response,
    token: str = Depends(get_token_from_request),
    current_user: User = Depends(get_current_user),
    clinic: Clinic = Depends(resolve_clinic),
) -> dict[str, Any]:
    # Authentication must be evaluated before optional tenant resolution. A
    # missing host/clinic mapping is not an authentication failure and must
    # never turn an unauthenticated session probe into a misleading 404.
    payload = decode_token(token)
    access_expires_at = datetime.fromtimestamp(float(payload["exp"]), tz=timezone.utc)
    workspace_context_available = bool(getattr(current_user, "current_has_clinic_access", False))
    # A stored `uz-cyrl` is legitimate (STORABLE_LANGUAGE_CODES) and used to be
    # silently rewritten to "en" here — the Cyrillic reader's own setting was
    # read back as English on every session probe.
    preferred_language = getattr(current_user, "preferred_language", None)
    if preferred_language not in STORABLE_LANGUAGE_CODES:
        preferred_language = "en"
    authorized_clinic = (
        getattr(current_user, "current_clinic", clinic) if workspace_context_available else None
    )
    # The SPA and API intentionally use sibling origins (uzcure.com and
    # api.uzcure.com), so the page cannot read the API's double-submit cookie.
    # Return the signed token through this authenticated, no-store endpoint for
    # each fresh tab. Reuse a valid cookie instead of rotating it, otherwise
    # opening one tab would invalidate mutations already open in another.
    csrf_token = reuse_or_issue_csrf_token(request, response)

    return {
        "authenticated": True,
        "user_id": current_user.id,
        "role": current_user.role,
        "current_clinic_id": getattr(authorized_clinic, "id", None),
        "current_clinic_slug": getattr(authorized_clinic, "slug", None),
        "workspace_context_available": workspace_context_available,
        "workspace_read_only": payload.get("workspace_read_only") is True,
        # Whether this session was opened from the public sign-in page's
        # "explore a workspace" buttons rather than with credentials. The client
        # needs it to say so on screen: the demonstration tenant carries plain
        # patient names and real-looking drug regimens, and without a marker a
        # clinician evaluating the product cannot tell demonstration data from
        # their own. workspace_context_available is not that signal — it is
        # has_clinic_access, and true for real clinicians too. This claim is set
        # only by /auth/workspace-access.
        "workspace_session": payload.get("workspace_session") is True,
        # Set by get_current_user from the stored specialty, the same value the API hold uses.
        "specialty_required": getattr(current_user, "current_specialty_required", False) is True,
        "csrf_token": csrf_token,
        "preferred_language": preferred_language,
        "access_expires_at": access_expires_at,
    }


@router.get(
    "/me",
    response_model=AuthMeResponse,
    response_model_exclude_none=True,
    summary="Get current user profile",
    description="Returns the authenticated user's profile, role, and current clinic context.",
    responses={401: {"description": "Not authenticated"}},
)
def me(
    current_user: User = Depends(get_current_user),
    clinic: Clinic = Depends(resolve_clinic),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    clinic = getattr(current_user, "current_clinic", None) or clinic
    has_clinic_access = bool(getattr(current_user, "current_has_clinic_access", False))

    # Doctor gating: a doctor may use clinical features only when their Doctor
    # profile is verified AND they hold an active membership in the resolved
    # clinic. Non-doctors leave these null (frontend treats null as "not gated").
    is_doctor_verified = None
    membership_status = None
    if current_user.role == "doctor":
        doctor_row = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()
        is_doctor_verified = bool(doctor_row and doctor_row.is_verified)
        active_membership = get_active_doctor_membership(db, current_user.id, clinic.id)
        membership_status = "active" if active_membership else "inactive"

    return {
        "id": current_user.id,
        "role": current_user.role,
        "full_name": current_user.full_name,
        "phone": current_user.phone,
        "phone_verified": bool(getattr(current_user, "phone_verified", False)),
        "onboarding_completed": _compute_onboarding_completed(
            db=db,
            user=current_user,
            has_clinic_access=has_clinic_access,
        ),
        "current_clinic_id": clinic.id,
        "current_clinic_slug": clinic.slug,
        "current_clinic_name": clinic.name,
        "has_clinic_access": has_clinic_access,
        "is_doctor_verified": is_doctor_verified,
        "membership_status": membership_status,
    }


@router.patch(
    "/me",
    response_model=AuthMeResponse,
    response_model_exclude_none=True,
    summary="Update current user profile",
    description="Patch the authenticated user's editable profile fields (name).",
    responses={
        401: {"description": "Not authenticated"},
        422: {"description": "Validation error"},
    },
)
def update_me(
    payload: AuthMeUpdateRequest,
    current_user: User = Depends(get_current_user),
    clinic: Clinic = Depends(resolve_clinic),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    clinic = getattr(current_user, "current_clinic", None) or clinic
    if payload.full_name is not None:
        current_user.full_name = payload.full_name.strip()
    if payload.preferred_language is not None:
        current_user.preferred_language = payload.preferred_language

    db.add(current_user)
    db.commit()
    db.refresh(current_user)

    has_clinic_access = bool(getattr(current_user, "current_has_clinic_access", False))
    return {
        "id": current_user.id,
        "role": current_user.role,
        "full_name": current_user.full_name,
        "phone": current_user.phone,
        "phone_verified": bool(getattr(current_user, "phone_verified", False)),
        "onboarding_completed": _compute_onboarding_completed(
            db=db,
            user=current_user,
            has_clinic_access=has_clinic_access,
        ),
        "current_clinic_id": clinic.id,
        "current_clinic_slug": clinic.slug,
        "current_clinic_name": clinic.name,
        "has_clinic_access": has_clinic_access,
    }


@router.get(
    "/sessions",
    response_model=AuthSessionsResponse,
    response_model_exclude_none=True,
    summary="List active sessions",
    description="Returns all sessions (active and revoked) for the current user, "
    "ordered by most recent first.",
    responses={401: {"description": "Not authenticated"}},
)
def list_sessions(
    include_revoked: bool = False,
    limit: int = 20,
    stale_days: int = 30,
    token: str = Depends(get_token_from_request),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """List user sessions.

    Active = `is_active AND revoked_at IS NULL AND (expires_at IS NULL OR
    expires_at > now) AND last_seen_at >= now - stale_days`. The last_seen_at
    clause defends against rows that were never re-touched (e.g. tokens minted
    but never refreshed). Stale rows are lazily marked revoked so future calls
    are clean.
    """
    from sqlalchemy import or_, and_

    current_sid: Optional[int] = None
    try:
        payload = decode_token(token)
        raw_sid = payload.get("sid")
        if raw_sid is not None:
            current_sid = int(raw_sid)
    except Exception:
        current_sid = None

    limit = max(1, min(limit, 100))
    stale_days = max(1, min(stale_days, 365))
    now = datetime.now(timezone.utc)
    stale_cutoff = now - timedelta(days=stale_days)

    # Lazy cleanup: revoke sessions that are expired or stale and still flagged
    # active. This keeps the visible list short without a background job.
    expired_or_stale = (
        db.query(UserSession)
        .filter(
            UserSession.user_id == current_user.id,
            UserSession.revoked_at.is_(None),
            UserSession.is_active.is_(True),
            or_(
                and_(
                    UserSession.expires_at.isnot(None),
                    UserSession.expires_at < now,
                ),
                and_(
                    UserSession.last_seen_at.isnot(None),
                    UserSession.last_seen_at < stale_cutoff,
                ),
            ),
        )
        .all()
    )
    if expired_or_stale:
        for row in expired_or_stale:
            if current_sid is not None and row.id == current_sid:
                continue  # never auto-revoke the caller
            row.is_active = False
            row.revoked_at = now
        db.commit()

    query = db.query(UserSession).filter(UserSession.user_id == current_user.id)
    if not include_revoked:
        query = query.filter(
            UserSession.revoked_at.is_(None),
            UserSession.is_active.is_(True),
            or_(
                UserSession.expires_at.is_(None),
                UserSession.expires_at > now,
            ),
            or_(
                UserSession.last_seen_at.is_(None),
                UserSession.last_seen_at >= stale_cutoff,
            ),
        )
    sessions = (
        query.order_by(UserSession.created_at.desc(), UserSession.id.desc()).limit(limit).all()
    )
    most_recent_active_id = next(
        (s.id for s in sessions if s.is_active and s.revoked_at is None),
        None,
    )
    return {
        "sessions": [
            {
                "id": s.id,
                "is_active": bool(s.is_active) and s.revoked_at is None,
                "is_current": (
                    s.id == current_sid
                    if current_sid is not None
                    else s.id == most_recent_active_id
                ),
                "device_info": s.device_info,
                "ip_address": s.ip_address,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "last_seen_at": s.last_seen_at.isoformat() if s.last_seen_at else None,
                "expires_at": s.expires_at.isoformat() if s.expires_at else None,
                "revoked_at": s.revoked_at.isoformat() if s.revoked_at else None,
            }
            for s in sessions
        ]
    }


# ============================================================================
# BUG-AUTH-3 FIX: Phone OTP routes Flutter expects
# ============================================================================
# BUG-AUTH-4 FIX: Logout endpoint
# ============================================================================


@router.post(
    "/logout",
    response_model=LogoutResponse,
    summary="Logout and invalidate session",
    description="Invalidates all active sessions for the current user server-side "
    "and clears the HttpOnly access token cookie.",
    responses={401: {"description": "Not authenticated"}},
)
def logout(
    request: Request,
    response: Response,  # For clearing cookie
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from datetime import datetime, timezone

    sessions = (
        db.query(UserSession)
        .filter(
            UserSession.user_id == current_user.id,
            UserSession.is_active.is_(True),
            UserSession.revoked_at.is_(None),
        )
        .all()
    )
    now = datetime.now(timezone.utc)
    for s in sessions:
        s.is_active = False
        s.revoked_at = now
    db.commit()

    logger.info("auth_logout user_id=%s sessions_revoked=%s", current_user.id, len(sessions))
    record_auth_event(
        db,
        action="logout",
        user=current_user,
        detail=f"sessions_revoked={len(sessions)}",
        success=True,
        request=request,
    )

    # Clear every auth cookie (access + legacy access + refresh + csrf)
    # so the browser stops authenticating as this user.
    clear_auth_cookies(response)

    return {"status": "logged_out", "message": "Session invalidated"}


# ─── Authenticated password change ──────────────────────────────────────────


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1, max_length=200)
    new_password: str = Field(..., min_length=8, max_length=200)


@router.post(
    "/password/change",
    summary="Change password (authenticated)",
    description="Change the current user's password. Requires old password match. "
    "Revokes all other active sessions on success.",
    responses={
        400: {"description": "Old password incorrect or new password invalid"},
        401: {"description": "Not authenticated"},
    },
)
@limiter.limit("5/minute")
def change_password(
    request: Request,
    payload: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _ = request
    if not current_user.hashed_password or not verify_password(
        payload.old_password, current_user.hashed_password
    ):
        raise HTTPException(
            status_code=400,
            detail=get_message(MessageKey.OLD_PASSWORD_INCORRECT),
        )
    if payload.old_password == payload.new_password:
        raise HTTPException(
            status_code=400,
            detail=get_message(MessageKey.NEW_PASSWORD_SAME),
        )

    now = datetime.now(timezone.utc)
    current_user.hashed_password = get_password_hash(payload.new_password)
    clear_temporary_password(current_user)
    current_user.updated_at = now
    current_user.refresh_token_hash = None
    current_user.refresh_token_jti = None
    current_user.refresh_token_expires_at = None

    db.query(UserSession).filter(
        UserSession.user_id == current_user.id,
        UserSession.revoked_at.is_(None),
        UserSession.is_active.is_(True),
    ).update(
        {
            UserSession.is_active: False,
            UserSession.revoked_at: now,
        },
        synchronize_session=False,
    )
    db.commit()
    return {"status": "ok", "message": "Password updated"}


@router.delete(
    "/sessions/{session_id}",
    summary="Revoke a single session",
    description="Mark a session as revoked. Owner-only; the caller may only "
    "revoke sessions belonging to themselves.",
    responses={
        403: {"description": "Cannot revoke another user's session"},
        404: {"description": "Session not found"},
    },
)
def revoke_session(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session_row = db.query(UserSession).filter(UserSession.id == session_id).first()
    if not session_row:
        raise HTTPException(
            status_code=404,
            detail=get_message(MessageKey.SESSION_NOT_FOUND),
        )
    if session_row.user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail=get_message(MessageKey.CANNOT_REVOKE_OTHER_SESSION),
        )

    now = datetime.now(timezone.utc)
    session_row.is_active = False
    session_row.revoked_at = now
    db.commit()
    return {"status": "revoked", "session_id": session_id}


@router.post(
    "/sessions/revoke-others",
    summary="Revoke every active session except the current one",
    description="Bulk revokes every active session belonging to the caller "
    "except the one minted by the access token used on this request. "
    "Useful for 'Sign out everywhere' UX after suspicious activity.",
)
def revoke_other_sessions(
    token: str = Depends(get_token_from_request),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    current_sid: Optional[int] = None
    try:
        payload = decode_token(token)
        raw_sid = payload.get("sid")
        if raw_sid is not None:
            current_sid = int(raw_sid)
    except Exception:
        current_sid = None

    now = datetime.now(timezone.utc)
    query = db.query(UserSession).filter(
        UserSession.user_id == current_user.id,
        UserSession.revoked_at.is_(None),
        UserSession.is_active.is_(True),
    )
    if current_sid is not None:
        query = query.filter(UserSession.id != current_sid)

    affected = query.update(
        {UserSession.is_active: False, UserSession.revoked_at: now},
        synchronize_session=False,
    )
    db.commit()
    return {"status": "revoked", "revoked_count": int(affected)}


# ─── Password setup via one-time SMS link ────────────────────────────────────


class SetupPasswordRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=64)
    new_password: str = Field(..., min_length=8, max_length=128)


@router.post("/setup-password", tags=["Auth"])
@limiter.limit("5/hour")
def setup_password(
    request: Request,
    payload: SetupPasswordRequest,
    db: Session = Depends(get_db),
) -> dict:
    """Exchange a one-time setup token (sent via SMS) for a new patient password.

    Public endpoint — no authentication required.  The token is single-use
    and expires after 48 hours.
    """
    from app.models.password_setup_token import PasswordSetupToken

    record = db.query(PasswordSetupToken).filter(PasswordSetupToken.token == payload.token).first()

    if not record:
        raise HTTPException(
            status_code=400,
            detail=get_message(MessageKey.SETUP_TOKEN_INVALID),
        )

    if record.is_used:
        raise HTTPException(
            status_code=400,
            detail=get_message(MessageKey.SETUP_TOKEN_USED),
        )

    now = datetime.now(timezone.utc)
    expires_at = record.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if now > expires_at:
        raise HTTPException(
            status_code=400,
            detail=get_message(MessageKey.SETUP_TOKEN_EXPIRED),
        )

    user = db.query(User).filter(User.id == record.user_id).first()
    if not user:
        raise HTTPException(
            status_code=400,
            detail=get_message(MessageKey.SETUP_TOKEN_INVALID),
        )

    user.hashed_password = get_password_hash(payload.new_password)
    clear_temporary_password(user)
    # Sessions opened with a temporary password would otherwise become fully
    # privileged the moment the flag clears; the password they rest on is gone.
    revoke_all_sessions(db, user)
    user.phone_verified = True
    record.is_used = True
    record.used_at = now

    db.commit()
    return {"status": "success", "message": get_message(MessageKey.PASSWORD_SET_SUCCESS)}
