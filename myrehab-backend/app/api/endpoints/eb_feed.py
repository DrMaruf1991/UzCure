"""
Doctor Evidence-Based Feed API v1.0
====================================
Endpoints for:
  - Doctor EB preferences (specialty, digest frequency)
  - EB evidence feed (personalized updates)
  - Mark evidence as read / expanded

Created: 2026-03-22
"""

from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict

from app.db.database import get_db
from app.api.deps import require_verified_doctor, get_user_id_as_int, get_current_user
from app.models.user import User
from app.models.doctor import Doctor, DoctorSpecialtyAudit
from app.services.doctor_specialty import (
    canonicalize_specialty,
    lock_doctor_row,
    pending_specialty_change,
    request_specialty_change,
    validate_subspecialties,
    specialty_confirmation_ready,
)
from app.models.eb_notification import (
    EBContent,
    EBEvidenceStore,
    DoctorEBPreferences,
    EBDoctorUpdate,
)
from app.services.doctor_specialty import public_specialty
from app.services.myhub_scope import first_in_scope, require_specialty_scope

router = APIRouter()


# ─── Schemas ──────────────────────────────────────────────────────────


class EBPreferencesUpdate(BaseModel):
    digest_frequency: Optional[str] = None  # daily, weekly, monthly
    include_study_types: Optional[List[str]] = None
    min_evidence_level: Optional[str] = None  # A, B, C
    min_sample_size: Optional[int] = None
    notification_channel: Optional[str] = None  # push, in_app


class EBPreferencesOut(BaseModel):
    specialty: Optional[str] = None
    subspecialties: Optional[List[str]] = None
    digest_frequency: str = "weekly"
    include_study_types: Optional[List[str]] = None
    min_evidence_level: str = "B"
    min_sample_size: int = 50
    notification_channel: str = "push"
    model_config = ConfigDict(from_attributes=True)


class EBEvidenceOut(BaseModel):
    id: int
    pmid: Optional[str] = None
    doi: Optional[str] = None
    title: str
    study_type: Optional[str] = None
    evidence_level: Optional[str] = None
    sample_size: Optional[int] = None
    specialty_tags: Optional[List[str]] = None
    source_society: Optional[str] = None
    published_date: Optional[str] = None
    summary: Optional[str] = None
    what_changed: Optional[str] = None
    why_it_matters: Optional[str] = None
    action_for_doctor: Optional[str] = None
    is_urgent: bool = False
    is_read: bool = False
    model_config = ConfigDict(from_attributes=True)


class EBContentOut(BaseModel):
    id: int
    content_type: str
    condition_category: str
    title: str
    body: str
    evidence_source: Optional[str] = None
    evidence_level: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


# ─── Doctor EB Preferences ────────────────────────────────────────────


@router.get("/preferences", response_model=EBPreferencesOut)
def get_eb_preferences(
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
):
    """Get doctor's EB feed preferences."""
    doctor = db.query(Doctor).filter(Doctor.user_id == get_user_id_as_int(current_user)).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")

    prefs = db.query(DoctorEBPreferences).filter(DoctorEBPreferences.doctor_id == doctor.id).first()

    if not prefs:
        # Return defaults based on doctor.specialty
        return EBPreferencesOut(
            specialty=public_specialty(doctor.specialty),
            digest_frequency="weekly",
            min_evidence_level="B",
            min_sample_size=50,
            notification_channel="push",
        )

    return prefs


class DoctorProfessionIn(BaseModel):
    """What a doctor declares about their own practice."""

    specialty: str
    subspecialties: Optional[List[str]] = None


@router.get("/profession", response_model=dict)
def get_profession(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return the profile-owned classification and any pending reviewed change."""
    if (current_user.role or "").lower() != "doctor":
        raise HTTPException(status_code=403, detail="Only a doctor can view a profession")
    doctor = db.query(Doctor).filter(Doctor.user_id == get_user_id_as_int(current_user)).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")
    pending = pending_specialty_change(db, doctor)
    return {
        "specialty": public_specialty(doctor.specialty),
        "subspecialties": list(doctor.subspecialties or []),
        "status": doctor.specialty_status,
        "version": doctor.specialty_version,
        "confirmed_at": doctor.specialty_confirmed_at,
        "is_verified": bool(doctor.is_verified),
        "pending_change": {
            "specialty": pending.requested_specialty,
            "subspecialties": list(pending.requested_subspecialties or []),
            "requested_at": pending.created_at,
        }
        if pending
        else None,
    }


@router.get("/specialties", response_model=dict)
def list_supported_specialties(response: Response = None):
    """Canonical classification vocabulary with practitioner-title labels in four languages.

    Doctors pick from it at sign-in; the system admin assigns from it; and every screen that
    shows a doctor's specialty — the patient's care team, caregiver views, public doctor
    profiles — renders the same titles from it (ADD-SPEC-001/008). It is plain vocabulary with
    no PHI, so it is public and cacheable.
    """
    from app.services.specialty_domains import (
        RETIRED_SPECIALTY_KEYS,
        SPECIALTY_DOMAINS,
        SPECIALTY_LABELS,
    )

    if response is not None:
        response.headers["Cache-Control"] = "public, max-age=3600"
    keys = sorted(SPECIALTY_DOMAINS)
    labels = {key: SPECIALTY_LABELS[key] for key in keys}
    # A retired key is not offered, but a stored profile may still hold it: label it as its
    # successor so no screen shows a raw key (intensive_care_medicine -> anesthesiology).
    for retired, successor in sorted(RETIRED_SPECIALTY_KEYS.items()):
        labels[retired] = SPECIALTY_LABELS[successor]
    return {"specialties": keys, "labels": labels}


@router.put("/profession", response_model=dict)
def declare_profession(
    data: DoctorProfessionIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Declare specialty and subspecialties. Callable BEFORE verification.

    THE CHICKEN AND EGG THIS RESOLVES
    ---------------------------------
    `PUT /preferences` is gated on `require_verified_doctor()`. An admin
    verifies a doctor by profession — but the doctor could not record a
    profession until they were verified, so the fact the admin needs was the
    one thing the system refused to collect. Every doctor stayed
    `specialty="unspecified"` and the admin approved blind.

    This endpoint is authenticated as a doctor but NOT gated on verification,
    because declaring what you practise is the input to the decision, not a
    privilege granted by it.

    It writes the doctor's own profile AND their EB preferences, so the
    evidence feed picks it up the moment they are verified.

    It does NOT set is_verified. Only an admin can, via
    POST /admin/doctors/verify — a doctor claiming a specialty must never be
    able to approve themselves.
    """
    if (current_user.role or "").lower() != "doctor":
        raise HTTPException(status_code=403, detail="Only a doctor can declare a profession")

    try:
        specialty = canonicalize_specialty(data.specialty)
        subs = validate_subspecialties(specialty, data.subspecialties)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Row lock shared with every specialty writer (lock_doctor_row): a concurrent first
    # declaration waits here and then sees the committed specialty, so it becomes a change
    # request instead of silently replacing it (external review F2).
    doctor = db.query(Doctor).filter(Doctor.user_id == get_user_id_as_int(current_user)).first()
    if doctor:
        lock_doctor_row(db, doctor)
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")

    previous_specialty = doctor.specialty
    previous_subspecialties = list(doctor.subspecialties or [])
    changed = previous_specialty != specialty or previous_subspecialties != subs
    # Only a doctor who already HAS a specialty is changing one. "unspecified" (the column
    # default) is no specialty, so a verified doctor's first choice is a declaration, not a
    # change: sending it to clinic review left Doctor.specialty on the placeholder, and the
    # doctor could neither pass the specialty hold nor open MyHub until an admin acted.
    had_specialty = public_specialty(previous_specialty) is not None
    if doctor.is_verified and had_specialty and changed:
        request_specialty_change(
            db, doctor, specialty, subs, actor_user_id=get_user_id_as_int(current_user)
        )
        db.commit()
        return {
            "status": "specialty_change_requires_review",
            "specialty": public_specialty(previous_specialty),
            "subspecialties": previous_subspecialties,
            "requested_specialty": specialty,
            "requested_subspecialties": subs,
            "is_verified": True,
        }

    # Confirmed only under system-admin authority: verified doctor, clinic-approved
    # membership, clinic active in UzCure. Otherwise pending until those hold.
    resulting_status = "verified" if specialty_confirmation_ready(db, doctor) else "pending"
    # An unchanged resubmission is a no-op when it would not move the status, and ALWAYS
    # when the specialty is already confirmed: the readiness predicate decides whether a
    # pending choice may be promoted, never whether a system admin's confirmation stands.
    # (External review F4: the system admin assigns without requiring a clinic membership,
    # so re-saving that specialty computed "pending" and downgraded the confirmation.)
    if not changed and (
        doctor.specialty_status == "verified" or doctor.specialty_status == resulting_status
    ):
        return {
            "status": "saved",
            "specialty": public_specialty(doctor.specialty),
            "subspecialties": list(doctor.subspecialties or []),
            "is_verified": bool(doctor.is_verified),
        }
    db.add(
        DoctorSpecialtyAudit(
            doctor_id=doctor.id,
            changed_by_user_id=get_user_id_as_int(current_user),
            previous_specialty=previous_specialty,
            previous_subspecialties=previous_subspecialties,
            requested_specialty=specialty,
            requested_subspecialties=subs,
            previous_status=doctor.specialty_status,
            resulting_status=resulting_status,
            reason="initial_declaration" if not had_specialty else "profile_update",
        )
    )
    doctor.specialty = specialty
    doctor.subspecialties = subs
    doctor.specialty_status = resulting_status
    doctor.specialty_version = (doctor.specialty_version or 0) + 1
    # The same confirmation transition as assignment and automatic confirmation: a choice
    # that lands verified records when (external review F6: it stayed NULL here, and
    # reconciliation never revisits a verified row); a choice that lands pending is not
    # confirmed, whatever an earlier specialty's timestamp said.
    doctor.specialty_confirmed_at = (
        datetime.now(timezone.utc) if resulting_status == "verified" else None
    )

    prefs = db.query(DoctorEBPreferences).filter(DoctorEBPreferences.doctor_id == doctor.id).first()
    if not prefs:
        prefs = DoctorEBPreferences(doctor_id=doctor.id)
        db.add(prefs)
    # Compatibility mirror only. Personalization reads the Doctor profile.
    prefs.specialty = specialty
    prefs.subspecialties = subs

    db.commit()
    return {
        "status": "saved",
        "specialty": specialty,
        "subspecialties": subs,
        # The doctor should see their own state, not guess at it.
        "is_verified": bool(doctor.is_verified),
    }


@router.put("/preferences", response_model=dict)
def update_eb_preferences(
    data: EBPreferencesUpdate,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
):
    """Update doctor's EB feed preferences."""
    doctor = db.query(Doctor).filter(Doctor.user_id == get_user_id_as_int(current_user)).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")

    prefs = db.query(DoctorEBPreferences).filter(DoctorEBPreferences.doctor_id == doctor.id).first()

    if not prefs:
        prefs = DoctorEBPreferences(doctor_id=doctor.id)
        db.add(prefs)

    allowed = {
        "digest_frequency",
        "include_study_types",
        "min_evidence_level",
        "min_sample_size",
        "notification_channel",
    }
    for field, value in data.model_dump(exclude_unset=True).items():
        if field not in allowed:
            continue
        setattr(prefs, field, value)

    db.commit()
    return {"status": "updated"}


# ─── EB Evidence Feed ─────────────────────────────────────────────────


@router.get("/feed", response_model=List[EBEvidenceOut])
def get_eb_feed(
    limit: int = 20,
    study_type: Optional[str] = None,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
):
    """
    Get personalized EB evidence feed for current doctor.
    Returns latest evidence matching doctor's specialty.
    """
    # Preferences tune delivery only; the verified Doctor profile is authoritative.
    # One scope for every MyHub section (app/services/myhub_scope.py): the specialty
    # AND the declared subspecialties; `contains([specialty])` ignored subspecialties.
    # Evidence tags are written by the ingestion job as vocabulary keys, so the scope
    # terms select in the database; the Python match re-checks every row.
    scope = require_specialty_scope(db, get_user_id_as_int(current_user))
    doctor = scope.doctor
    query = db.query(EBEvidenceStore).filter(
        EBEvidenceStore.is_active == True,
        EBEvidenceStore.specialty_tags.overlap(sorted(scope.terms)),
    )

    if study_type:
        query = query.filter(EBEvidenceStore.study_type == study_type)

    evidence_list = first_in_scope(
        query.order_by(EBEvidenceStore.ingested_at.desc(), EBEvidenceStore.id.desc()),
        lambda row: row.specialty_tags,
        scope,
        limit,
    )

    # Check which ones are read
    read_ids = set()
    if evidence_list:
        ev_ids = [e.id for e in evidence_list]
        read_records = (
            db.query(EBDoctorUpdate.evidence_id)
            .filter(
                EBDoctorUpdate.doctor_id == doctor.id,
                EBDoctorUpdate.evidence_id.in_(ev_ids),
                EBDoctorUpdate.read_at.isnot(None),
            )
            .all()
        )
        read_ids = {r.evidence_id for r in read_records}

    return [
        EBEvidenceOut(
            id=e.id,
            pmid=e.pmid,
            doi=e.doi,
            title=e.title,
            study_type=e.study_type,
            evidence_level=e.evidence_level,
            sample_size=e.sample_size,
            specialty_tags=e.specialty_tags,
            source_society=e.source_society,
            published_date=e.published_date.isoformat() if e.published_date else None,
            summary=e.summary_en,
            what_changed=e.what_changed,
            why_it_matters=e.why_it_matters,
            action_for_doctor=e.action_for_doctor,
            is_urgent=e.is_urgent or False,
            is_read=e.id in read_ids,
        )
        for e in evidence_list
    ]


@router.post("/feed/{evidence_id}/read", response_model=dict)
def mark_evidence_read(
    evidence_id: int,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
):
    """Mark an evidence item as read."""
    doctor = db.query(Doctor).filter(Doctor.user_id == get_user_id_as_int(current_user)).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")

    # Find or create delivery record
    record = (
        db.query(EBDoctorUpdate)
        .filter(
            EBDoctorUpdate.doctor_id == doctor.id,
            EBDoctorUpdate.evidence_id == evidence_id,
        )
        .first()
    )

    if not record:
        record = EBDoctorUpdate(
            doctor_id=doctor.id,
            evidence_id=evidence_id,
            delivery_type="feed_view",
        )
        db.add(record)

    record.read_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": "marked_read"}


@router.post("/feed/{evidence_id}/expand", response_model=dict)
def mark_evidence_expanded(
    evidence_id: int,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
):
    """Mark an evidence item as expanded (doctor clicked full summary)."""
    doctor = db.query(Doctor).filter(Doctor.user_id == get_user_id_as_int(current_user)).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")

    record = (
        db.query(EBDoctorUpdate)
        .filter(
            EBDoctorUpdate.doctor_id == doctor.id,
            EBDoctorUpdate.evidence_id == evidence_id,
        )
        .first()
    )

    if not record:
        record = EBDoctorUpdate(
            doctor_id=doctor.id,
            evidence_id=evidence_id,
            delivery_type="feed_view",
        )
        db.add(record)

    record.expanded_at = datetime.now(timezone.utc)
    if not record.read_at:
        record.read_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": "marked_expanded"}


# ─── EB Content (Admin read-only view) ───────────────────────────────


@router.get("/content", response_model=List[EBContentOut])
def list_eb_content(
    content_type: Optional[str] = None,
    condition_category: Optional[str] = None,
    language: str = "en",
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
):
    """List active EB content (education, fear reassurance, nutrition tips)."""
    query = db.query(EBContent).filter(EBContent.is_active == True)

    if content_type:
        query = query.filter(EBContent.content_type == content_type)
    if condition_category:
        query = query.filter(EBContent.condition_category == condition_category)

    items = query.order_by(EBContent.content_type, EBContent.sort_order).all()

    return [
        EBContentOut(
            id=item.id,
            content_type=item.content_type,
            condition_category=item.condition_category,
            title=item.get_title(language),
            body=item.get_body(language),
            evidence_source=item.evidence_source,
            evidence_level=item.evidence_level,
        )
        for item in items
    ]
