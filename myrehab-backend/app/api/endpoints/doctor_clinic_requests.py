"""
Doctor Clinic Join Requests API
================================
Endpoints for doctors to send join requests to clinics and view their status.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from sqlalchemy import and_
from typing import Optional
from datetime import datetime, timezone

from app.api.deps import get_db, require_doctor
from app.core.messages import get_message, MessageKey
from app.schemas.responses import GenericEndpointResponse
from app.schemas.clinic_admin import (
    DoctorJoinRequestCreate,
    JoinRequestResponse,
    JoinRequestListResponse,
    ClinicListForDoctorsResponse,
    ClinicListItem,
)
from app.models.user import User
from app.models.doctor import Doctor
from app.models.clinic import Clinic
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.services.doctor_specialty import public_specialty

router = APIRouter()

REOPENABLE_MEMBERSHIP_STATUSES = {"left", "rejected"}


def _resolve_direction(initiated_by: str) -> Optional[str]:
    if initiated_by == "doctor":
        return "outgoing"
    if initiated_by == "admin":
        return "incoming"
    return None


def _build_join_request_response(
    db: Session,
    membership: DoctorClinicMembership,
    current_user: User,
    doctor: Optional[Doctor],
) -> JoinRequestResponse:
    clinic = db.query(Clinic).filter(Clinic.id == membership.clinic_id).first()
    return JoinRequestResponse(
        id=membership.id,
        doctor_user_id=membership.doctor_user_id,
        doctor_name=current_user.full_name,
        doctor_specialty=public_specialty(doctor.specialty if doctor else None),
        clinic_id=membership.clinic_id,
        clinic_name=clinic.name if clinic else "Unknown",
        status=membership.status,
        initiated_by=membership.initiated_by,
        direction=_resolve_direction(membership.initiated_by),
        title=membership.title,
        employment_type=membership.employment_type,
        created_at=membership.created_at,
    )


def _list_doctor_memberships(
    db: Session,
    doctor_user_id: int,
    include_outgoing: bool,
    include_incoming: bool,
    status_filter: Optional[str] = None,
) -> list[DoctorClinicMembership]:
    query = db.query(DoctorClinicMembership).filter(
        DoctorClinicMembership.doctor_user_id == doctor_user_id
    )

    initiated_by_values: list[str] = []
    if include_outgoing:
        initiated_by_values.append("doctor")
    if include_incoming:
        initiated_by_values.append("admin")

    if not initiated_by_values:
        return []

    query = query.filter(DoctorClinicMembership.initiated_by.in_(initiated_by_values))
    if status_filter:
        query = query.filter(DoctorClinicMembership.status == status_filter)

    return query.order_by(DoctorClinicMembership.created_at.desc()).all()


@router.get("/clinics", response_model=ClinicListForDoctorsResponse)
def list_available_clinics(
    db: Session = Depends(get_db), current_user: User = Depends(require_doctor())
):
    """
    List all active clinics that a doctor can request to join.

    Only shows clinics where the doctor is not already a member.
    """
    # Get all active clinics
    all_clinics = db.query(Clinic).filter(Clinic.is_active == True).all()

    # Get clinics where doctor is already a member
    existing_memberships = (
        db.query(DoctorClinicMembership)
        .filter(DoctorClinicMembership.doctor_user_id == current_user.id)
        .all()
    )

    # Show all active clinics unless the doctor is already an active member.
    # Pending invitations and other non-active membership states stay visible.
    blocked_clinic_ids = {m.clinic_id for m in existing_memberships if m.status == "active"}

    # Clinics with left/rejected memberships are still shown so doctor can re-request.
    available_clinics = [
        ClinicListItem(
            id=clinic.id,
            name=clinic.name,
            city=clinic.city,
            country=clinic.country,
            is_active=clinic.is_active,
        )
        for clinic in all_clinics
        if clinic.id not in blocked_clinic_ids
    ]

    return ClinicListForDoctorsResponse(clinics=available_clinics, total=len(available_clinics))


@router.post(
    "/join-requests", response_model=JoinRequestResponse, status_code=status.HTTP_201_CREATED
)
def create_join_request(
    request: DoctorJoinRequestCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_doctor()),
):
    """
    Doctor sends a join request to a clinic.

    Creates a membership with status='invited' and initiated_by='doctor'.
    """
    # Verify clinic exists and is active
    clinic = db.query(Clinic).filter(Clinic.id == request.clinic_id).first()
    if not clinic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.CLINIC_NOT_FOUND)
        )

    if not clinic.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.CLINIC_NOT_ACCEPTING_DOCTORS),
        )

    # Get doctor profile for response defaults
    doctor = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()

    # Check if membership already exists
    existing = (
        db.query(DoctorClinicMembership)
        .filter(
            and_(
                DoctorClinicMembership.doctor_user_id == current_user.id,
                DoctorClinicMembership.clinic_id == request.clinic_id,
            )
        )
        .first()
    )

    if existing:
        if existing.status == "invited" and existing.initiated_by == "admin":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=get_message(MessageKey.CLINIC_INVITATION_PENDING),
            )
        if existing.status == "invited":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=get_message(MessageKey.CLINIC_REQUEST_PENDING),
            )
        if existing.status == "active":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=get_message(MessageKey.CLINIC_ALREADY_MEMBER),
            )
        if existing.status == "suspended":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=get_message(MessageKey.CLINIC_MEMBERSHIP_SUSPENDED),
            )
        if existing.status in REOPENABLE_MEMBERSHIP_STATUSES:
            existing.status = "invited"
            existing.initiated_by = "doctor"
            existing.left_at = None
            if not existing.employment_type:
                existing.employment_type = "employee"
            db.commit()
            db.refresh(existing)

            return JoinRequestResponse(
                id=existing.id,
                doctor_user_id=current_user.id,
                doctor_name=current_user.full_name,
                doctor_specialty=public_specialty(doctor.specialty if doctor else None),
                clinic_id=clinic.id,
                clinic_name=clinic.name,
                status=existing.status,
                initiated_by=existing.initiated_by,
                direction=_resolve_direction(existing.initiated_by),
                title=existing.title,
                employment_type=existing.employment_type,
                created_at=existing.created_at,
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=get_message(MessageKey.CLINIC_MEMBERSHIP_EXISTS),
            )

    # Create join request
    membership = DoctorClinicMembership(
        doctor_user_id=current_user.id,
        clinic_id=request.clinic_id,
        status="invited",
        initiated_by="doctor",
        employment_type="employee",
    )

    db.add(membership)
    db.commit()
    db.refresh(membership)

    # Build response
    response = JoinRequestResponse(
        id=membership.id,
        doctor_user_id=current_user.id,
        doctor_name=current_user.full_name,
        doctor_specialty=public_specialty(doctor.specialty if doctor else None),
        clinic_id=clinic.id,
        clinic_name=clinic.name,
        status=membership.status,
        initiated_by=membership.initiated_by,
        direction=_resolve_direction(membership.initiated_by),
        title=membership.title,
        employment_type=membership.employment_type,
        created_at=membership.created_at,
    )

    return response


@router.get("/join-requests", response_model=JoinRequestListResponse)
def list_my_join_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_doctor()),
    scope: str = Query(
        "all",
        description="all|outgoing|incoming. all includes both doctor requests and clinic invitations.",
    ),
    status_filter: Optional[str] = Query(
        None,
        description="Optional status filter: invited|active|rejected|left|suspended",
    ),
):
    """
    List doctor clinic request history.

    Default scope is `all` so doctor can see both sent requests and admin invitations
    in one endpoint (avoids missing invites in clients that only call this route).
    """
    normalized_scope = (scope or "all").strip().lower()
    if normalized_scope not in {"all", "outgoing", "incoming"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.CLINIC_INVITATION_INVALID_SCOPE),
        )

    include_outgoing = normalized_scope in {"all", "outgoing"}
    include_incoming = normalized_scope in {"all", "incoming"}

    memberships = _list_doctor_memberships(
        db=db,
        doctor_user_id=current_user.id,
        include_outgoing=include_outgoing,
        include_incoming=include_incoming,
        status_filter=status_filter,
    )

    doctor = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()
    requests = []
    for m in memberships:
        requests.append(
            _build_join_request_response(
                db=db, membership=m, current_user=current_user, doctor=doctor
            )
        )

    return JoinRequestListResponse(requests=requests, total=len(requests))


@router.post("/invitations/{membership_id}/accept", response_model=JoinRequestResponse)
def accept_clinic_invitation(
    membership_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_doctor()),
):
    """
    Doctor accepts a clinic invitation.

    Changes status from 'invited' to 'active' for admin-initiated invitations.
    """
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            and_(
                DoctorClinicMembership.id == membership_id,
                DoctorClinicMembership.doctor_user_id == current_user.id,
                DoctorClinicMembership.initiated_by == "admin",
            )
        )
        .first()
    )

    if not membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.INVITE_NOT_FOUND)
        )

    if membership.status != "invited":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.CLINIC_INVITATION_CANNOT_ACCEPT),
        )

    # Accept invitation
    membership.status = "active"
    membership.joined_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(membership)

    # Get clinic info
    clinic = db.query(Clinic).filter(Clinic.id == membership.clinic_id).first()
    doctor = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()

    return JoinRequestResponse(
        id=membership.id,
        doctor_user_id=membership.doctor_user_id,
        doctor_name=current_user.full_name,
        doctor_specialty=public_specialty(doctor.specialty if doctor else None),
        clinic_id=membership.clinic_id,
        clinic_name=clinic.name if clinic else "Unknown",
        status=membership.status,
        initiated_by=membership.initiated_by,
        direction=_resolve_direction(membership.initiated_by),
        title=membership.title,
        employment_type=membership.employment_type,
        created_at=membership.created_at,
    )


@router.post("/invitations/{membership_id}/reject", response_model=GenericEndpointResponse)
def reject_clinic_invitation(
    membership_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_doctor()),
):
    """
    Doctor rejects a clinic invitation.

    Marks invitation as rejected.
    """
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            and_(
                DoctorClinicMembership.id == membership_id,
                DoctorClinicMembership.doctor_user_id == current_user.id,
                DoctorClinicMembership.initiated_by == "admin",
                DoctorClinicMembership.status == "invited",
            )
        )
        .first()
    )

    if not membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.INVITE_NOT_FOUND)
        )

    membership.status = "rejected"
    membership.left_at = datetime.now(timezone.utc)
    db.commit()

    return {"success": True, "message": "Invitation rejected", "membership_id": membership_id}
