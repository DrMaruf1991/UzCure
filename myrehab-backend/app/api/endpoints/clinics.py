"""
Clinic Admin API — CRUD for multi-tenancy.
"""

import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel, ConfigDict
from typing import List, Optional

from app.db.database import get_db
from app.services.admin_audit import record_admin_action
from app.services.clinic_membership_counts import active_doctor_counts
from app.api.deps import require_admin
from app.models.clinic import Clinic
from app.models.clinic_domain import ClinicDomain
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.user import User
from app.schemas.responses import (
    ClinicListResponse,
    ClinicActionResponse,
    ClinicStatsResponse,
    ClinicDetailResponse,
)
from app.services.doctor_specialty import public_specialty

logger = logging.getLogger(__name__)

router = APIRouter()


class ClinicCreate(BaseModel):
    name: str
    slug: str
    address: Optional[str] = None
    city: Optional[str] = None
    country: str = "UZ"
    phone: Optional[str] = None
    email: Optional[str] = None
    license_number: Optional[str] = None
    max_patients: int = 500
    max_doctors: int = 50
    plan_tier: str = "standard"


class ClinicUpdate(BaseModel):
    name: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    max_patients: Optional[int] = None
    max_doctors: Optional[int] = None
    is_active: Optional[bool] = None
    plan_tier: Optional[str] = None


class ClinicDomainCreate(BaseModel):
    domain: str
    is_primary: bool = False


class ClinicDomainItem(BaseModel):
    id: int
    domain: str
    is_primary: bool
    is_active: bool


class DoctorMembershipCreate(BaseModel):
    doctor_user_id: int
    title: Optional[str] = None


class ClinicDoctorItem(BaseModel):
    doctor_user_id: int
    doctor_profile_id: Optional[int] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    specialty: Optional[str] = None
    is_verified: bool = False
    is_active: bool = True
    membership_id: int
    membership_status: str
    title: Optional[str] = None
    is_primary_membership: bool = False
    joined_at: Optional[datetime] = None
    left_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ClinicDoctorListResponse(BaseModel):
    total: int
    page: int
    limit: int
    doctors: List[ClinicDoctorItem]


class ClinicPatientItem(BaseModel):
    patient_id: int
    user_id: Optional[int] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    diagnosis: Optional[str] = None
    enrollment_status: str
    is_active: bool = True
    enrolled_at: Optional[datetime] = None
    discharged_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ClinicPatientListResponse(BaseModel):
    total: int
    page: int
    limit: int
    patients: List[ClinicPatientItem]


@router.get("/", response_model=ClinicListResponse, include_in_schema=False)
@router.get("", response_model=ClinicListResponse)
def list_clinics(
    page: int = 1,
    limit: int = 20,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """List clinics with pagination and aggregate stats."""
    safe_page = max(1, page)
    safe_limit = max(1, min(limit, 200))
    offset = (safe_page - 1) * safe_limit

    total_count = db.query(Clinic).count()
    clinics = db.query(Clinic).order_by(Clinic.id).offset(offset).limit(safe_limit).all()
    clinic_ids = [clinic.id for clinic in clinics]

    active_doctors_by_clinic = {}
    active_patients_by_clinic = {}
    if clinic_ids:
        # Doctors only: the membership table also holds clinic administrators.
        active_doctors_by_clinic = active_doctor_counts(db, clinic_ids)

        patient_rows = (
            db.query(
                Patient.clinic_id,
                func.count(Patient.id),
            )
            .filter(
                Patient.clinic_id.in_(clinic_ids),
                Patient.enrollment_status == "active",
            )
            .group_by(Patient.clinic_id)
            .all()
        )
        active_patients_by_clinic = {
            clinic_id: patient_count for clinic_id, patient_count in patient_rows
        }

    clinic_items = [
        {
            "id": c.id,
            "name": c.name,
            "slug": c.slug,
            "city": c.city,
            "country": c.country,
            "is_active": c.is_active,
            "plan_tier": c.plan_tier,
            "max_patients": c.max_patients,
            "max_doctors": c.max_doctors,
            "active_doctors": active_doctors_by_clinic.get(c.id, 0),
            "active_patients": active_patients_by_clinic.get(c.id, 0),
        }
        for c in clinics
    ]

    total_active_clinics = db.query(Clinic).filter(Clinic.is_active.is_(True)).count()
    total_active_doctors = sum(active_doctor_counts(db).values())
    total_active_patients = (
        db.query(func.count(Patient.id)).filter(Patient.enrollment_status == "active").scalar() or 0
    )
    total_pages = ((total_count - 1) // safe_limit + 1) if total_count > 0 else 0

    return {
        "total_count": int(total_count),
        "total_active_clinics": int(total_active_clinics),
        "total_active_doctors": int(total_active_doctors),
        "total_active_patients": int(total_active_patients),
        "page": safe_page,
        "limit": safe_limit,
        "total_pages": total_pages,
        "clinics": clinic_items,
    }


# POST accepted with or without trailing slash. FastAPI's default behaviour is
# to 307-redirect `/api/admin/clinics` -> `/api/admin/clinics/`, but some HTTP
# clients (and certain nginx rewrite configs) drop the POST body on the
# redirect hop and surface this to the caller as a 404. Registering both
# paths bypasses the redirect entirely.
@router.post("/", response_model=ClinicActionResponse, include_in_schema=False)
@router.post("", response_model=ClinicActionResponse)
def create_clinic(
    req: ClinicCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """Create a new clinic."""
    existing = db.query(Clinic).filter(Clinic.slug == req.slug).first()
    if existing:
        raise HTTPException(409, f"Clinic with slug '{req.slug}' already exists")

    clinic = Clinic(**req.model_dump())
    db.add(clinic)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        error_text = str(getattr(exc, "orig", exc))
        if "clinics_slug_key" in error_text or (
            "unique constraint" in error_text and "slug" in error_text
        ):
            raise HTTPException(409, f"Clinic with slug '{req.slug}' already exists") from exc
        if "clinics_pkey" in error_text:
            raise HTTPException(
                409, "Clinic ID sequence is out of sync. Run migrations to repair sequences."
            ) from exc
        raise
    db.refresh(clinic)
    record_admin_action(
        db,
        actor=current_user,
        action="create",
        resource_type="clinic",
        resource_id=clinic.id,
    )
    return {"status": "created", "clinic_id": clinic.id}


@router.get("/{clinic_id}", response_model=ClinicDetailResponse)
def get_clinic_detail(
    clinic_id: int,
    include_clinic_admins: bool = True,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """Get clinic detail. Optionally include active clinic admins."""
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(404, "Clinic not found")

    clinic_admins = []
    if include_clinic_admins:
        admin_rows = (
            db.query(User, DoctorClinicMembership)
            .join(DoctorClinicMembership, DoctorClinicMembership.doctor_user_id == User.id)
            .filter(
                DoctorClinicMembership.clinic_id == clinic_id,
                DoctorClinicMembership.status == "active",
                User.role == "clinic_admin",
            )
            .order_by(
                DoctorClinicMembership.is_primary_membership.desc(),
                DoctorClinicMembership.joined_at.desc(),
                DoctorClinicMembership.id.desc(),
            )
            .all()
        )
        clinic_admins = [
            {
                "id": user.id,
                "full_name": user.full_name,
                "phone": user.phone,
                "is_active": user.is_active,
                "membership_status": membership.status,
                "title": membership.title,
                "is_primary_membership": bool(membership.is_primary_membership),
                "joined_at": membership.joined_at.isoformat() if membership.joined_at else None,
            }
            for user, membership in admin_rows
        ]

    return {
        "clinic": {
            "id": clinic.id,
            "name": clinic.name,
            "slug": clinic.slug,
            "address": clinic.address,
            "city": clinic.city,
            "country": clinic.country,
            "phone": clinic.phone,
            "email": clinic.email,
            "license_number": clinic.license_number,
            "max_patients": clinic.max_patients,
            "max_doctors": clinic.max_doctors,
            "is_active": clinic.is_active,
            "plan_tier": clinic.plan_tier,
            "created_at": clinic.created_at.isoformat() if clinic.created_at else None,
            "updated_at": clinic.updated_at.isoformat() if clinic.updated_at else None,
        },
        "clinic_admins": clinic_admins,
        "admins_included": include_clinic_admins,
    }


@router.put("/{clinic_id}", response_model=ClinicActionResponse)
def update_clinic(
    clinic_id: int,
    req: ClinicUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """Update clinic settings."""
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(404, "Clinic not found")

    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(clinic, field, value)
    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="update",
        resource_type="clinic",
        resource_id=clinic_id,
    )
    return {"status": "updated", "clinic_id": clinic_id}


@router.delete("/{clinic_id}", response_model=ClinicActionResponse)
def delete_clinic(
    clinic_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """Soft-delete clinic by deactivating it."""
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(404, "Clinic not found")

    clinic.is_active = False
    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="delete",
        resource_type="clinic",
        resource_id=clinic_id,
    )
    return {"status": "deleted", "clinic_id": clinic_id}


@router.get("/{clinic_id}/stats", response_model=ClinicStatsResponse)
def get_clinic_stats(
    clinic_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """Get clinic usage statistics."""
    from app.models.rehab_plan import RehabPlan

    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(404, "Clinic not found")

    patient_count = (
        db.query(func.count(Patient.id))
        .filter(
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .scalar()
        or 0
    )

    # Doctors only (clinic administrators hold memberships too); drives max_doctors.
    doctor_count = active_doctor_counts(db, [clinic_id]).get(clinic_id, 0)

    enrolled_user_ids = {
        user_id
        for (user_id,) in db.query(Patient.user_id)
        .filter(
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
            Patient.user_id.isnot(None),
        )
        .all()
    }
    enrolled_user_ids.update(
        doctor_user_id
        for (doctor_user_id,) in db.query(DoctorClinicMembership.doctor_user_id)
        .filter(
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status == "active",
        )
        .all()
    )

    plan_count = (
        db.query(func.count(RehabPlan.id)).filter(RehabPlan.clinic_id == clinic_id).scalar() or 0
    )

    return {
        "clinic_id": clinic_id,
        "stats": {
            "name": clinic.name,
            "slug": clinic.slug,
            "users": len(enrolled_user_ids),
            "patients": patient_count,
            "doctors": doctor_count,
            "plans": plan_count,
            "limits": {
                "max_patients": clinic.max_patients,
                "max_doctors": clinic.max_doctors,
                # Clamp to 0 — over-subscribed clinics shouldn't send the
                # UI a negative "remaining" value that breaks progress bars.
                "doctors_remaining": max(0, clinic.max_doctors - doctor_count),
                "patients_remaining": max(0, clinic.max_patients - patient_count),
                "is_doctors_overbooked": doctor_count > clinic.max_doctors,
                "is_patients_overbooked": patient_count > clinic.max_patients,
            },
        },
    }


@router.post("/{clinic_id}/domains", response_model=ClinicActionResponse)
def add_clinic_domain(
    clinic_id: int,
    payload: ClinicDomainCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(404, "Clinic not found")

    domain = (payload.domain or "").strip().lower()
    if not domain:
        raise HTTPException(400, "domain must be a non-empty string")
    # Basic shape check so the DB doesn't reject hostile / malformed input with
    # a 500. We accept subdomains and wildcard-style hosts but reject obvious
    # garbage (spaces, scheme prefixes, etc).
    if " " in domain or "/" in domain or domain.startswith(("http:", "https:")):
        raise HTTPException(400, "domain must be a bare hostname (no scheme, no path)")

    existing = db.query(ClinicDomain).filter(ClinicDomain.domain == domain).first()
    if existing:
        raise HTTPException(409, "Domain already mapped")

    try:
        if payload.is_primary:
            db.query(ClinicDomain).filter(ClinicDomain.clinic_id == clinic_id).update(
                {"is_primary": False},
                synchronize_session=False,
            )

        item = ClinicDomain(
            clinic_id=clinic_id,
            domain=domain,
            is_primary=payload.is_primary,
            is_active=True,
        )
        db.add(item)
        db.commit()
        db.refresh(item)
    except IntegrityError as exc:
        db.rollback()
        error_text = str(getattr(exc, "orig", exc))
        # Race-condition: another request inserted the same domain between our
        # earlier uniqueness check and the commit.
        if "clinic_domains_domain_key" in error_text or "unique" in error_text.lower():
            raise HTTPException(409, "Domain already mapped") from exc
        logger.error(
            "clinic_domain_insert_failed",
            extra={"clinic_id": clinic_id, "domain": domain, "error": error_text[:400]},
            exc_info=True,
        )
        raise HTTPException(500, "Failed to persist clinic domain") from exc
    except Exception as exc:
        db.rollback()
        logger.error(
            "clinic_domain_unexpected_error",
            extra={
                "clinic_id": clinic_id,
                "domain": domain,
                "error_type": type(exc).__name__,
                "error": str(exc)[:400],
            },
            exc_info=True,
        )
        raise HTTPException(500, "Failed to persist clinic domain") from exc

    record_admin_action(
        db,
        actor=current_user,
        action="add_domain",
        resource_type="clinic_domain",
        resource_id=clinic_id,
        detail=f"domain={domain}",
    )
    return {"status": "domain_created", "clinic_id": clinic_id}


@router.get("/{clinic_id}/domains", response_model=List[ClinicDomainItem])
def list_clinic_domains(
    clinic_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    domains = (
        db.query(ClinicDomain)
        .filter(ClinicDomain.clinic_id == clinic_id)
        .order_by(ClinicDomain.is_primary.desc(), ClinicDomain.id.asc())
        .all()
    )
    return [
        {
            "id": d.id,
            "domain": d.domain,
            "is_primary": d.is_primary,
            "is_active": d.is_active,
        }
        for d in domains
    ]


@router.post("/{clinic_id}/doctors", response_model=ClinicActionResponse)
def attach_doctor_to_clinic(
    clinic_id: int,
    payload: DoctorMembershipCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(404, "Clinic not found")

    doctor = db.query(User).filter(User.id == payload.doctor_user_id, User.role == "doctor").first()
    if not doctor:
        raise HTTPException(404, "Doctor user not found")

    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.doctor_user_id == doctor.id,
        )
        .first()
    )

    if membership:
        membership.status = "active"
        membership.left_at = None
        if payload.title:
            membership.title = payload.title
    else:
        membership = DoctorClinicMembership(
            clinic_id=clinic_id,
            doctor_user_id=doctor.id,
            title=payload.title,
            status="active",
        )
        db.add(membership)

    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="attach",
        resource_type="doctor",
        resource_id=doctor.id,
        detail=f"clinic_id={clinic_id}",
    )
    return {"status": "doctor_attached", "clinic_id": clinic_id}


@router.get("/{clinic_id}/doctors", response_model=ClinicDoctorListResponse)
def list_clinic_doctors(
    clinic_id: int,
    include_inactive: bool = Query(False, description="Include suspended/left memberships"),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """List doctors in a clinic with membership + doctor-profile details.

    Defaults to active memberships only. Pagination uses ``page`` / ``limit``
    so the admin UI can render large clinics without pulling everything.
    """
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(404, "Clinic not found")

    base = (
        db.query(DoctorClinicMembership, User, Doctor)
        .join(User, User.id == DoctorClinicMembership.doctor_user_id)
        .outerjoin(Doctor, Doctor.user_id == User.id)
        .filter(DoctorClinicMembership.clinic_id == clinic_id)
    )
    if not include_inactive:
        base = base.filter(DoctorClinicMembership.status == "active")

    total = base.count()
    offset = (page - 1) * limit
    rows = (
        base.order_by(
            DoctorClinicMembership.is_primary_membership.desc(),
            DoctorClinicMembership.joined_at.desc(),
            DoctorClinicMembership.id.desc(),
        )
        .offset(offset)
        .limit(limit)
        .all()
    )

    doctors = [
        ClinicDoctorItem(
            doctor_user_id=user.id,
            doctor_profile_id=doctor.id if doctor else None,
            full_name=user.full_name,
            phone=user.phone,
            specialty=public_specialty(doctor.specialty if doctor else None),
            is_verified=bool(doctor.is_verified) if doctor else False,
            is_active=bool(user.is_active),
            membership_id=membership.id,
            membership_status=membership.status,
            title=membership.title,
            is_primary_membership=bool(membership.is_primary_membership),
            joined_at=membership.joined_at,
            left_at=membership.left_at,
        )
        for membership, user, doctor in rows
    ]
    return ClinicDoctorListResponse(total=total, page=page, limit=limit, doctors=doctors)


@router.get("/{clinic_id}/patients", response_model=ClinicPatientListResponse)
def list_clinic_patients(
    clinic_id: int,
    status_filter: Optional[str] = Query(
        None,
        alias="status",
        description="Filter by enrollment_status: active | paused | discharged",
    ),
    include_inactive: bool = Query(
        False,
        description="When no explicit status is passed, include non-active rows too",
    ),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """List patients enrolled in a clinic.

    Default behavior mirrors ``/api/admin/patients?clinic_id={id}`` but
    with correct ``total`` count (full row count, not the page size) and
    without the ``include_inactive`` short-circuit that would silently
    override an explicit ``status`` filter.
    """
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(404, "Clinic not found")

    valid_statuses = {"active", "paused", "discharged"}
    if status_filter is not None and status_filter not in valid_statuses:
        raise HTTPException(
            400,
            f"status must be one of: {', '.join(sorted(valid_statuses))}",
        )

    base = (
        db.query(Patient, User)
        .outerjoin(User, User.id == Patient.user_id)
        .filter(Patient.clinic_id == clinic_id)
    )
    if status_filter is not None:
        base = base.filter(Patient.enrollment_status == status_filter)
    elif not include_inactive:
        base = base.filter(Patient.enrollment_status == "active")

    total = base.count()
    offset = (page - 1) * limit
    rows = (
        base.order_by(Patient.created_at.desc(), Patient.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    patients = [
        ClinicPatientItem(
            patient_id=patient.id,
            user_id=patient.user_id,
            full_name=user.full_name if user else None,
            phone=user.phone if user else None,
            diagnosis=getattr(patient, "diagnosis", None),
            enrollment_status=patient.enrollment_status or "active",
            is_active=bool(user.is_active) if user else True,
            enrolled_at=getattr(patient, "enrolled_at", None)
            or getattr(patient, "created_at", None),
            discharged_at=getattr(patient, "discharged_at", None),
        )
        for patient, user in rows
    ]
    return ClinicPatientListResponse(total=total, page=page, limit=limit, patients=patients)


@router.delete("/{clinic_id}/doctors/{doctor_user_id}", response_model=ClinicActionResponse)
def detach_doctor_from_clinic(
    clinic_id: int,
    doctor_user_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    if not clinic:
        raise HTTPException(404, "Clinic not found")

    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.doctor_user_id == doctor_user_id,
            DoctorClinicMembership.status == "active",
        )
        .first()
    )
    if not membership:
        raise HTTPException(404, "Active doctor membership not found")

    now = datetime.now(timezone.utc)
    membership.status = "left"
    membership.left_at = now

    active_assignments = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
        )
        .all()
    )
    for assignment in active_assignments:
        assignment.status = "transferred"
        assignment.episode_ended_at = now
        assignment.ended_reason = "doctor_removed_from_clinic"

    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="detach",
        resource_type="doctor",
        resource_id=doctor_user_id,
        detail=f"clinic_id={clinic_id}",
    )
    return {"status": "doctor_detached", "clinic_id": clinic_id}
