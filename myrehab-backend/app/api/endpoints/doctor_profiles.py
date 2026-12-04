from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from typing import Optional, List
from datetime import datetime

from app.api.deps import require_doctor
from app.core.messages import get_message, MessageKey
from app.schemas.responses import GenericEndpointResponse
from app.api.deps.tenant import resolve_clinic
from app.db.database import get_db
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_review import DoctorReview
from app.models.user import User
from app.services.doctor_specialty import public_specialty

router = APIRouter()


# ===== SCHEMAS =====


class ProfileVisibilityUpdate(BaseModel):
    is_public_profile: bool


class DoctorProfileUpdateRequest(BaseModel):
    """Payload for a doctor to update their own professional profile. Specialty is admin-only."""

    full_name: Optional[str] = Field(
        None, description="Doctor's full name", min_length=2, max_length=150
    )
    bio: Optional[str] = Field(None, description="Professional biography")
    experience_years: Optional[int] = Field(None, ge=0, le=100, description="Years of experience")
    portfolio_summary: Optional[str] = Field(
        None, description="Summary of past experience/portfolio"
    )


class PublicDoctorReviewResponse(BaseModel):
    """Safe review data for public display."""

    rating: int
    feedback_summary: Optional[str] = None
    reviewed_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PublicDoctorListResponse(BaseModel):
    """Doctor listing for public discovery (no PII, no email)."""

    public_slug: str
    full_name: str
    specialty: Optional[str] = None
    experience_years: Optional[int] = None
    rating_avg: Optional[float] = None
    review_count: int
    current_clinics: List[str]

    model_config = ConfigDict(from_attributes=True)


class PublicDoctorDetailResponse(BaseModel):
    """Full public doctor profile (safe fields only)."""

    public_slug: str
    full_name: str
    specialty: Optional[str] = None
    bio: Optional[str] = None
    experience_years: Optional[int] = None
    portfolio_summary: Optional[str] = None
    rating_avg: Optional[float] = None
    review_count: int
    current_clinics: List[dict]
    recent_reviews: List[PublicDoctorReviewResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


# ===== AUTHENTICATED ENDPOINTS =====


@router.get("/me/profile", response_model=GenericEndpointResponse)
def get_my_doctor_profile(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_doctor()),
    clinic: Clinic = Depends(resolve_clinic),
):
    # Get doctor profile
    doctor = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()
    if not doctor:
        doctor = Doctor(user_id=current_user.id)
        db.add(doctor)
        db.commit()

    memberships = (
        db.query(DoctorClinicMembership, Clinic)
        .join(Clinic, Clinic.id == DoctorClinicMembership.clinic_id)
        .filter(DoctorClinicMembership.doctor_user_id == current_user.id)
        .order_by(DoctorClinicMembership.status.desc(), DoctorClinicMembership.joined_at.desc())
        .all()
    )

    return {
        "doctor_user_id": current_user.id,
        "full_name": current_user.full_name,
        "specialty": public_specialty(doctor.specialty),
        "subspecialties": list(doctor.subspecialties or []),
        "specialty_status": doctor.specialty_status,
        "specialty_version": doctor.specialty_version,
        "specialty_confirmed_at": doctor.specialty_confirmed_at,
        "bio": doctor.bio,
        "experience_years": doctor.experience_years,
        "portfolio_summary": doctor.portfolio_summary,
        "is_public_profile": doctor.is_public_profile,
        "is_verified": doctor.is_verified,
        "current_clinic_id": clinic.id,
        "current_clinic": {
            "id": clinic.id,
            "name": clinic.name,
            "slug": clinic.slug,
        },
        "current_doctor_membership": {
            "clinic_id": current_user.current_doctor_membership.clinic_id,
            "status": current_user.current_doctor_membership.status,
            "title": current_user.current_doctor_membership.title,
            "joined_at": current_user.current_doctor_membership.joined_at,
            "left_at": current_user.current_doctor_membership.left_at,
        }
        if getattr(current_user, "current_doctor_membership", None)
        else None,
        "memberships": [
            {
                "clinic_id": clinic.id,
                "clinic_name": clinic.name,
                "clinic_slug": clinic.slug,
                "status": m.status,
                "title": m.title,
                "joined_at": m.joined_at,
                "left_at": m.left_at,
            }
            for m, clinic in memberships
        ],
    }


@router.patch("/me/profile/visibility", response_model=GenericEndpointResponse)
def update_profile_visibility(
    payload: ProfileVisibilityUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_doctor()),
):
    doctor = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()
    if not doctor:
        doctor = Doctor(user_id=current_user.id)
        db.add(doctor)

    doctor.is_public_profile = payload.is_public_profile
    db.commit()
    return {
        "doctor_user_id": current_user.id,
        "is_public_profile": doctor.is_public_profile,
    }


@router.put("/me/profile", response_model=GenericEndpointResponse)
def update_doctor_profile(
    payload: DoctorProfileUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_doctor()),
):
    """
    Update doctor's personal and professional information.
    """
    # 1. Update User level info (full_name)
    if payload.full_name is not None:
        current_user.full_name = payload.full_name.strip()

    # 2. Get or create Doctor profile
    doctor = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()
    if not doctor:
        doctor = Doctor(user_id=current_user.id)
        db.add(doctor)

    # 3. Update Doctor level info (specialty is admin-only — verified credential)
    if payload.bio is not None:
        doctor.bio = payload.bio.strip()
    if payload.experience_years is not None:
        doctor.experience_years = payload.experience_years
    if payload.portfolio_summary is not None:
        doctor.portfolio_summary = payload.portfolio_summary.strip()

    db.commit()
    db.refresh(current_user)
    db.refresh(doctor)

    return {
        "doctor_user_id": current_user.id,
        "full_name": current_user.full_name,
        "specialty": public_specialty(doctor.specialty),
        "bio": doctor.bio,
        "experience_years": doctor.experience_years,
        "portfolio_summary": doctor.portfolio_summary,
    }


@router.post("/me/clinics/{clinic_id}/switch", response_model=GenericEndpointResponse)
def switch_active_clinic(
    clinic_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_doctor()),
):
    membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == current_user.id,
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status == "active",
        )
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.DOCTOR_NOT_ACTIVE_MEMBER)
        )

    return {
        "doctor_user_id": current_user.id,
        "current_clinic_id": clinic_id,
        "note": "Clinic context is domain-resolved. Use the clinic domain or X-Clinic-Slug header instead of persisting active_clinic_id.",
    }


# ===== PUBLIC ENDPOINTS (No Auth) =====


@router.get("/public", response_model=List[PublicDoctorListResponse])
def list_public_doctors(
    q: Optional[str] = Query(default=None, description="Search by name"),
    specialty: Optional[str] = Query(default=None, description="Filter by specialty"),
    clinic_id: Optional[int] = Query(default=None, description="Filter by clinic"),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """
    List public doctors (discoverable, no email/phone exposed).

    Uses Doctor model with specialty, rating, portfolio fields.
    """
    query = (
        db.query(User, Doctor)
        .join(Doctor, Doctor.user_id == User.id)
        .filter(
            User.role == "doctor",
            User.is_active.is_(True),
            Doctor.is_public_profile.is_(True),
            # A doctor with no public slug cannot be opened.
            #
            # This listing used to fall back to a synthesised "dr-{user_id}",
            # which is never persisted, while GET /public/{slug} resolves
            # strictly on Doctor.public_slug -- so every such row was a dead
            # link. Live production served three doctors and all three 404'd.
            #
            # Requiring the slug here removes the cause. The alternative,
            # generating and storing a slug during a listing, would publish a
            # public identity nobody curated, from a GET.
            Doctor.public_slug.isnot(None),
            Doctor.public_slug != "",
        )
    )

    # User.full_name is Fernet-encrypted; SQL ilike on ciphertext won't match
    # plaintext, so name filtering happens after decryption in Python.
    name_needle = q.strip().lower() if q else None

    if specialty:
        query = query.filter(Doctor.specialty.ilike("%{}%".format(specialty)))

    if clinic_id is not None:
        query = query.join(
            DoctorClinicMembership,
            DoctorClinicMembership.doctor_user_id == User.id,
        ).filter(
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status == "active",
        )

    rows = query.order_by(Doctor.rating_avg.desc(), Doctor.review_count.desc()).all()
    if name_needle:
        rows = [(u, d) for (u, d) in rows if u.full_name and name_needle in u.full_name.lower()]
    results = rows[:limit]

    # Batch the active-clinic lookup for the whole page in ONE query instead of
    # one per doctor (was 1+N on a public, unauthenticated listing endpoint).
    user_ids = [u.id for u, _ in results]
    clinics_by_doctor: dict[int, list[str]] = {}
    if user_ids:
        membership_rows = (
            db.query(DoctorClinicMembership.doctor_user_id, Clinic.name)
            .join(Clinic, Clinic.id == DoctorClinicMembership.clinic_id)
            .filter(
                DoctorClinicMembership.doctor_user_id.in_(user_ids),
                DoctorClinicMembership.status == "active",
            )
            .all()
        )
        for doctor_user_id, clinic_name in membership_rows:
            clinics_by_doctor.setdefault(doctor_user_id, []).append(clinic_name)

    response = []
    for user, doctor in results:
        clinic_names = clinics_by_doctor.get(user.id, [])

        response.append(
            PublicDoctorListResponse(
                # Guaranteed non-empty by the query filter above; no fallback,
                # because a slug this endpoint invents is a slug the detail
                # endpoint cannot resolve.
                public_slug=doctor.public_slug,
                full_name=user.full_name,
                specialty=public_specialty(doctor.specialty),
                experience_years=doctor.experience_years,
                rating_avg=doctor.rating_avg,
                review_count=doctor.review_count,
                current_clinics=clinic_names,
            )
        )

    return response


@router.get("/public/{slug}", response_model=PublicDoctorDetailResponse)
def get_public_doctor_profile(
    slug: str,
    db: Session = Depends(get_db),
):
    """
    Get full public doctor profile by slug (from Doctor model).
    Shows specialty, bio, portfolio, rating, anonymized reviews.
    Hides email, phone, patient data.
    """
    doctor = db.query(Doctor).filter(Doctor.public_slug == slug).first()

    if not doctor:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.DOCTOR_NOT_FOUND)
        )

    user = db.query(User).filter(User.id == doctor.user_id).first()

    if not user or not user.is_active or not doctor.is_public_profile:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.DOCTOR_PROFILE_NOT_PUBLIC),
        )

    memberships = (
        db.query(DoctorClinicMembership, Clinic)
        .join(Clinic, Clinic.id == DoctorClinicMembership.clinic_id)
        .filter(
            DoctorClinicMembership.doctor_user_id == user.id,
            DoctorClinicMembership.status == "active",
        )
        .order_by(DoctorClinicMembership.is_primary_membership.desc())
        .all()
    )

    current_clinics = [{"name": c.name, "slug": c.slug} for _, c in memberships]

    recent_reviews = (
        db.query(DoctorReview)
        .filter(
            DoctorReview.doctor_user_id == user.id,
            DoctorReview.is_public.is_(True),
            DoctorReview.is_anonymized.is_(True),
        )
        .order_by(DoctorReview.reviewed_at.desc())
        .limit(10)
        .all()
    )

    return PublicDoctorDetailResponse(
        # Unreachable fallback removed: this row was fetched BY public_slug, so
        # the column equals the slug in the path and cannot be null here. The
        # same "dr-{id}" fallback on the LISTING endpoint was reachable, and it
        # emitted slugs this very endpoint could not resolve.
        public_slug=doctor.public_slug,
        full_name=user.full_name,
        specialty=public_specialty(doctor.specialty),
        bio=doctor.bio,
        experience_years=doctor.experience_years,
        portfolio_summary=doctor.portfolio_summary,
        rating_avg=doctor.rating_avg,
        review_count=doctor.review_count,
        current_clinics=current_clinics,
        recent_reviews=[
            PublicDoctorReviewResponse(
                rating=r.rating,
                feedback_summary=r.feedback_summary,
                reviewed_at=r.reviewed_at,
            )
            for r in recent_reviews
        ],
    )
