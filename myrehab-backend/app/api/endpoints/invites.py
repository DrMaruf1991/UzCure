from app.core.config import settings
import logging
from app.core.messages import get_message, MessageKey

logger = logging.getLogger(__name__)

"""
Patient Invite API Endpoints - Multi-Channel Delivery
======================================================
Supports: Telegram, SMS, Manual copy
"""
from datetime import datetime
from typing import List, Optional, Literal
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Request
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict
from app.db.database import get_db
from app.api.deps import require_verified_doctor, get_current_clinic_id
from app.models.user import User
from app.models.patient import Patient
from app.models.doctor_patient import DoctorPatient
from app.models.invite_token import InviteToken, InviteStatus
from app.models.rehab_plan import RehabPlan
from app.services.sms_service import sms_service
from app.core.security import get_password_hash
from app.core.rate_limit import limiter

from app.schemas.responses import (
    InviteAcceptResponse,
    InviteActionResponse,
    InviteValidationResponse,
    StatusResponse,
)

router = APIRouter()


# ===== SCHEMAS =====


class InviteCreate(BaseModel):
    patient_name: str
    patient_phone: Optional[str] = None
    diagnosis_hint: Optional[str] = None
    plan_id: Optional[int] = None  # Link to existing plan
    expires_hours: int = 72
    delivery_method: Literal["manual", "sms"] = "manual"


class InviteResponse(BaseModel):
    id: int
    token: str
    invite_url: str
    patient_name: str
    status: str
    expires_at: datetime
    created_at: datetime
    delivery_method: Optional[str] = None
    delivery_status: Optional[str] = None
    plan_id: Optional[int] = None

    model_config = ConfigDict(from_attributes=True)


class InviteAccept(BaseModel):
    token: str
    phone: str
    password: str
    full_name: str


class InviteSend(BaseModel):
    invite_id: int
    method: Literal["sms"]
    destination: Optional[str] = None


# ===== DELIVERY FUNCTIONS =====


async def deliver_invite_sms(phone: str, invite_url: str, patient_name: str) -> bool:
    """Send invite via SMS."""
    try:
        message = f"UzCure: Siz reabilitatsiya dasturiga taklif qilindingiz. Havola: {invite_url}"

        result = await sms_service.send_sms(phone, message)
        if result.get("success"):
            return True

        logger.error(f"[SMS Invite] send failed: {result.get('error')}")
        return False
    except Exception as e:
        logger.error(f"[SMS Invite] Error: {e}")
        return False


# ===== ENDPOINTS =====


@router.post("/create", response_model=InviteResponse)
def create_invite(
    invite_data: InviteCreate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Create invite token with optional plan link and delivery method."""

    if invite_data.delivery_method == "sms" and not invite_data.patient_phone:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.PHONE_REQUIRED_SMS))

    # Create invite
    invite = InviteToken.create_invite(
        doctor_id=current_user.id,
        patient_name=invite_data.patient_name,
        patient_phone=invite_data.patient_phone,
        diagnosis_hint=invite_data.diagnosis_hint,
        expires_hours=invite_data.expires_hours,
    )
    invite.clinic_id = clinic_id

    # Link plan if provided
    if invite_data.plan_id:
        plan = (
            db.query(RehabPlan)
            .filter(
                RehabPlan.id == invite_data.plan_id,
                RehabPlan.doctor_id == current_user.id,
                RehabPlan.clinic_id == clinic_id,
            )
            .first()
        )
        if plan:
            invite.rehab_plan_id = invite_data.plan_id

    db.add(invite)
    db.commit()
    db.refresh(invite)

    invite_url = f"{settings.APP_BASE_URL}/invite/{invite.token}"
    delivery_status = "manual"

    if invite_data.delivery_method == "sms":
        background_tasks.add_task(
            deliver_invite_sms, invite_data.patient_phone, invite_url, invite_data.patient_name
        )
        delivery_status = "sending_sms"

    return InviteResponse(
        id=invite.id,
        token=invite.token,
        invite_url=invite_url,
        patient_name=invite.patient_name,
        status=invite.status.value,
        expires_at=invite.expires_at,
        created_at=invite.created_at,
        delivery_method=invite_data.delivery_method,
        delivery_status=delivery_status,
        plan_id=invite.rehab_plan_id,
    )


@router.post("/send", response_model=InviteActionResponse)
def send_invite(
    send_data: InviteSend,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Re-send existing invite via specific channel."""

    invite = (
        db.query(InviteToken)
        .filter(
            InviteToken.id == send_data.invite_id,
            InviteToken.doctor_id == current_user.id,
            InviteToken.clinic_id == clinic_id,
        )
        .first()
    )

    if not invite:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.INVITE_NOT_FOUND))
    if not invite.is_valid():
        raise HTTPException(status_code=400, detail=get_message(MessageKey.INVITE_EXPIRED))

    invite_url = f"{settings.APP_BASE_URL}/invite/{invite.token}"
    destination = send_data.destination

    if send_data.method == "sms":
        phone = destination or invite.patient_phone
        if not phone:
            raise HTTPException(status_code=400, detail=get_message(MessageKey.NO_PHONE_AVAILABLE))
        background_tasks.add_task(deliver_invite_sms, phone, invite_url, invite.patient_name)
        return {"status": "sms_queued", "message": f"Sending via SMS to {phone}"}

    raise HTTPException(status_code=400, detail=get_message(MessageKey.INVALID_METHOD))


@router.get("/validate/{token}", response_model=InviteValidationResponse)
@limiter.limit("10/minute")
def validate_invite(request: Request, token: str, db: Session = Depends(get_db)) -> dict:
    """Validate invite token (public).

    PHI removed: patient_name/doctor_name were leaked to anonymous token holders.
    Only the boolean validity, expiry, and has_plan flags are returned now.
    """
    invite = db.query(InviteToken).filter(InviteToken.token == token).first()
    if not invite:
        return {"valid": False, "message": "Invalid token"}
    if not invite.is_valid():
        return {"valid": False, "message": "Token expired or used"}
    return {
        "valid": True,
        "expires_at": invite.expires_at,
        "has_plan": invite.rehab_plan_id is not None,
    }


@router.post("/accept", response_model=InviteAcceptResponse)
@limiter.limit("3/hour")
def accept_invite(
    request: Request, accept_data: InviteAccept, db: Session = Depends(get_db)
) -> dict:
    """Patient accepts invite, creates account, and gets assigned plan."""

    invite = db.query(InviteToken).filter(InviteToken.token == accept_data.token).first()
    if not invite or not invite.is_valid():
        raise HTTPException(status_code=400, detail=get_message(MessageKey.INVITE_INVALID_TOKEN))

    # Create user. Identity PHI (full_name, phone) lives on the User row; the
    # clinic is bound through the Patient enrollment + DoctorClinicMembership,
    # not via columns on User (User has no clinic_id/active_clinic_id).
    user = User(
        hashed_password=get_password_hash(accept_data.password),
        full_name=accept_data.full_name,
        phone=accept_data.phone,
        role="patient",
        is_active=True,
        phone_verified=True,
    )
    db.add(user)
    db.flush()

    # Create patient enrollment. The doctor link is modeled by DoctorPatient
    # (created below) — Patient has no doctor_id/name/phone columns; name/phone
    # are read through Patient.user.
    patient = Patient(
        user_id=user.id,
        clinic_id=invite.clinic_id,
        diagnosis=invite.diagnosis_hint,
        enrollment_status="active",
    )
    db.add(patient)
    db.flush()

    # Link doctor-patient
    doctor_patient = DoctorPatient(
        doctor_id=invite.doctor_id,
        patient_id=patient.id,
        clinic_id=invite.clinic_id,
        status="active",
    )
    db.add(doctor_patient)

    # === ASSIGN PLAN TO PATIENT ===
    plan_assigned = False
    if invite.rehab_plan_id:
        plan = (
            db.query(RehabPlan)
            .filter(RehabPlan.id == invite.rehab_plan_id, RehabPlan.clinic_id == invite.clinic_id)
            .first()
        )
        if plan:
            plan.patient_id = patient.id
            plan_assigned = True

    # Mark invite as used
    invite.mark_used(patient.id)
    db.commit()

    try:
        from app.services.notification_router import notify
        from app.models.user import User as _User

        doctor = db.query(_User).filter(_User.id == invite.doctor_id).first()
        doctor_name = (doctor.full_name if doctor else None) or "Doctor"
        notify(
            db,
            "doctor_assigned",
            patient_id=patient.id,
            title="Sizga shifokor biriktirildi",
            body=doctor_name,
            reference_type="doctor_patient",
            reference_id=None,
        )
    except Exception:
        import logging as _logging

        _logging.getLogger(__name__).exception(
            "[invites.accept] notify doctor_assigned failed patient=%s doctor=%s",
            patient.id,
            invite.doctor_id,
        )

    return {
        "status": "accepted",
        "success": True,
        "message": "Account created successfully",
        "patient_id": patient.id,
        "doctor_id": invite.doctor_id,
        "plan_assigned": plan_assigned,
        "plan_id": invite.rehab_plan_id if plan_assigned else None,
    }


@router.get("/my", response_model=List[InviteResponse])
def list_my_invites(
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """List doctor's invites."""
    invites = (
        db.query(InviteToken)
        .filter(
            InviteToken.doctor_id == current_user.id,
            InviteToken.clinic_id == clinic_id,
        )
        .order_by(InviteToken.created_at.desc())
        .all()
    )

    return [
        InviteResponse(
            id=i.id,
            token=i.token,
            invite_url=f"{settings.APP_BASE_URL}/invite/{i.token}",
            patient_name=i.patient_name,
            status=i.status.value,
            expires_at=i.expires_at,
            created_at=i.created_at,
            plan_id=i.rehab_plan_id,
        )
        for i in invites
    ]


@router.delete("/{invite_id}", response_model=StatusResponse)
def cancel_invite(
    invite_id: int,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Cancel pending invite."""
    invite = (
        db.query(InviteToken)
        .filter(
            InviteToken.id == invite_id,
            InviteToken.doctor_id == current_user.id,
            InviteToken.clinic_id == clinic_id,
        )
        .first()
    )

    if not invite:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.INVITE_NOT_FOUND))
    if invite.status != InviteStatus.PENDING:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.CAN_ONLY_CANCEL_PENDING))

    invite.cancel()
    db.commit()
    return {"status": "cancelled", "message": "Invite cancelled"}
