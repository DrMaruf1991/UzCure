"""
Cross-Clinic Patient Retrieval API
==================================
Referral model: a viewing clinic (B) retrieves a patient already registered at
another clinic (A) on the UzCure platform, and is granted an AUDITED, REVOCABLE
READ-ACROSS into A's record. B starts its own enrollment/episode for the patient;
A's record remains the source of truth and is read-only to B.

Endpoints
  GET  /api/cross-clinic/lookup?phone=...   - does this patient exist elsewhere?
  POST /api/cross-clinic/retrieve           - create B-enrollment + grant (admin/doctor)
  GET  /api/cross-clinic/grants             - active grants for the current clinic
  POST /api/cross-clinic/grants/{id}/revoke - revoke a grant (admin)

Authorisation
  - lookup/retrieve: clinic_admin OR verified doctor of the current (viewing) clinic.
  - revoke: clinic_admin of the viewing OR origin clinic, or platform admin.

Safety
  - The grant is the ONLY thing that widens access; assert_patient_access reads it.
  - Read-across is READ-ONLY (writes always target B''s own enrollment).
  - All actions are attributable (granted_by/revoked_by) and logged.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import (
    get_db,
    get_current_user,
    get_current_clinic_id,
    get_user_id_as_int,
)
from app.core.encryption import hash_field
from app.models.user import User
from app.models.patient import Patient
from app.models.cross_clinic_access import CrossClinicAccess
from app.db.cross_clinic_read import origin_clinic_read
from app.models.exchange_governance import SCOPE_DIAGNOSES
from app.services import exchange_governance
from app.services.record_reconciliation import SourceFact, reconcile
from app.models.rehab_plan import RehabPlan
from app.models.daily_log import DailyLog
from app.models.rehab_progress import RehabProgress
from app.models.doctor_action import DoctorAction

logger = logging.getLogger(__name__)

router = APIRouter()


class CrossClinicLookupResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    found: bool
    patient_user_id: Optional[int] = None
    full_name: Optional[str] = None
    origin_clinic_ids: List[int] = Field(default_factory=list)
    already_enrolled_here: bool = False
    already_granted: bool = False


class CrossClinicRetrieveRequest(BaseModel):
    phone: str = Field(..., min_length=3, max_length=32)
    reason: Optional[str] = Field(default=None, max_length=200)


class CrossClinicRetrieveResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    patient_user_id: int
    viewing_patient_id: int
    origin_clinic_id: int
    origin_patient_id: int
    grant_id: int
    created_new_enrollment: bool


class CrossClinicGrantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    patient_user_id: int
    origin_clinic_id: int
    origin_patient_id: int
    viewing_clinic_id: int
    viewing_patient_id: Optional[int]
    granted_by_user_id: Optional[int]
    granted_at: datetime
    revoked_at: Optional[datetime]
    reason: Optional[str]


def _require_admin_or_doctor(current_user: User) -> str:
    role = getattr(current_user, "role", None)
    if role not in ("clinic_admin", "doctor", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a clinic admin or doctor may retrieve cross-clinic patients",
        )
    return role


def _audit(
    db: Session,
    *,
    actor_id: int,
    actor_role: Optional[str],
    action: str,
    resource_id: str,
    detail: str,
) -> None:
    """Write a security audit row to the canonical audit_logs table."""
    try:
        from app.models.audit_log import AuditLog

        db.add(
            AuditLog(
                event_type="cross_clinic_access",
                actor_id=actor_id,
                actor_role=actor_role,
                resource_type="patient",
                resource_id=str(resource_id),
                action=action,
                detail=detail,
                success="true",
            )
        )
    except Exception as exc:  # pragma: no cover - audit is non-fatal
        logger.warning("[xclinic] audit write failed (%s): %s | %s", exc, action, detail)


@router.get("/lookup", response_model=CrossClinicLookupResult)
def lookup_cross_clinic_patient(
    phone: Optional[str] = Query(None, min_length=3, max_length=32),
    name: Optional[str] = Query(None, min_length=2, max_length=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    viewing_clinic_id: int = Depends(get_current_clinic_id),
):
    """Find a platform patient by phone and/or name (exact, hash-based).

    At least one of ``phone`` or ``name`` is required. Both use indexed hash
    columns (phone_hash / full_name_hash) -> fast and PHI-safe (no row decrypt).
    Passing both narrows to a patient matching BOTH (disambiguates same-name).
    """
    _require_admin_or_doctor(current_user)

    phone_norm = (phone or "").strip()
    name_norm = (name or "").strip()
    if not phone_norm and not name_norm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide phone or name to search",
        )

    q = db.query(User).filter(User.role == "patient")
    if phone_norm:
        q = q.filter(User.phone_hash == hash_field(phone_norm))
    if name_norm:
        q = q.filter(User.full_name_hash == hash_field(name_norm))
    user = q.first()
    if not user:
        return CrossClinicLookupResult(found=False)

    enrollments = db.query(Patient).filter(Patient.user_id == user.id).all()
    origin_clinic_ids = [p.clinic_id for p in enrollments if p.clinic_id != viewing_clinic_id]
    already_here = any(p.clinic_id == viewing_clinic_id for p in enrollments)

    already_granted = (
        db.query(CrossClinicAccess.id)
        .filter(
            CrossClinicAccess.patient_user_id == user.id,
            CrossClinicAccess.viewing_clinic_id == viewing_clinic_id,
            CrossClinicAccess.revoked_at.is_(None),
        )
        .first()
        is not None
    )

    return CrossClinicLookupResult(
        found=True,
        patient_user_id=user.id,
        full_name=getattr(user, "full_name", None),
        origin_clinic_ids=sorted(set(origin_clinic_ids)),
        already_enrolled_here=already_here,
        already_granted=already_granted,
    )


@router.post(
    "/retrieve",
    response_model=CrossClinicRetrieveResult,
    status_code=status.HTTP_201_CREATED,
)
def retrieve_cross_clinic_patient(
    payload: CrossClinicRetrieveRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    viewing_clinic_id: int = Depends(get_current_clinic_id),
):
    """Retrieve an existing-elsewhere patient into THIS clinic + create a read grant."""
    actor_id = get_user_id_as_int(current_user)
    _require_admin_or_doctor(current_user)

    phone_norm = payload.phone.strip()
    user = (
        db.query(User)
        .filter(User.phone_hash == hash_field(phone_norm), User.role == "patient")
        .first()
    )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No patient with this phone is registered on the platform",
        )

    origin = (
        db.query(Patient)
        .filter(Patient.user_id == user.id, Patient.clinic_id != viewing_clinic_id)
        .order_by(Patient.id.asc())
        .first()
    )
    if not origin:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient exists but has no enrollment in another clinic to retrieve",
        )

    viewing_patient = (
        db.query(Patient)
        .filter(Patient.user_id == user.id, Patient.clinic_id == viewing_clinic_id)
        .first()
    )
    created_new = False
    if not viewing_patient:
        viewing_patient = Patient(
            user_id=user.id,
            clinic_id=viewing_clinic_id,
            enrollment_status="active",
        )
        db.add(viewing_patient)
        db.flush()
        created_new = True
    else:
        viewing_patient.enrollment_status = "active"

    grant = (
        db.query(CrossClinicAccess)
        .filter(
            CrossClinicAccess.patient_user_id == user.id,
            CrossClinicAccess.origin_clinic_id == origin.clinic_id,
            CrossClinicAccess.viewing_clinic_id == viewing_clinic_id,
            CrossClinicAccess.revoked_at.is_(None),
        )
        .first()
    )
    if not grant:
        grant = CrossClinicAccess(
            patient_user_id=user.id,
            origin_clinic_id=origin.clinic_id,
            origin_patient_id=origin.id,
            viewing_clinic_id=viewing_clinic_id,
            viewing_patient_id=viewing_patient.id,
            granted_by_user_id=actor_id,
            reason=payload.reason,
        )
        db.add(grant)
        db.flush()
    else:
        grant.origin_patient_id = origin.id
        grant.viewing_patient_id = viewing_patient.id

    _audit(
        db,
        actor_id=actor_id,
        actor_role=getattr(current_user, "role", None),
        action="cross_clinic_retrieve",
        resource_id=origin.id,
        detail=(
            f"user={user.id} origin_clinic={origin.clinic_id} "
            f"viewing_clinic={viewing_clinic_id} grant={grant.id}"
        ),
    )
    db.commit()

    logger.info(
        "[xclinic] retrieve: user=%s origin_clinic=%s viewing_clinic=%s grant=%s actor=%s",
        user.id,
        origin.clinic_id,
        viewing_clinic_id,
        grant.id,
        actor_id,
    )

    return CrossClinicRetrieveResult(
        patient_user_id=user.id,
        viewing_patient_id=viewing_patient.id,
        origin_clinic_id=origin.clinic_id,
        origin_patient_id=origin.id,
        grant_id=grant.id,
        created_new_enrollment=created_new,
    )


@router.get("/grants", response_model=List[CrossClinicGrantOut])
def list_cross_clinic_grants(
    include_revoked: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    viewing_clinic_id: int = Depends(get_current_clinic_id),
):
    _require_admin_or_doctor(current_user)
    q = db.query(CrossClinicAccess).filter(CrossClinicAccess.viewing_clinic_id == viewing_clinic_id)
    if not include_revoked:
        q = q.filter(CrossClinicAccess.revoked_at.is_(None))
    return [
        CrossClinicGrantOut.model_validate(g) for g in q.order_by(CrossClinicAccess.id.desc()).all()
    ]


@router.post("/grants/{grant_id}/revoke", response_model=CrossClinicGrantOut)
def revoke_cross_clinic_grant(
    grant_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    caller_clinic_id: int = Depends(get_current_clinic_id),
):
    """Revoke a grant. Allowed for clinic_admin of viewing OR origin clinic, or admin."""
    actor_id = get_user_id_as_int(current_user)
    role = getattr(current_user, "role", None)

    grant = db.query(CrossClinicAccess).filter(CrossClinicAccess.id == grant_id).first()
    if not grant:
        raise HTTPException(status_code=404, detail="Grant not found")

    is_platform_admin = role == "admin"
    is_party_clinic_admin = role == "clinic_admin" and caller_clinic_id in (
        grant.viewing_clinic_id,
        grant.origin_clinic_id,
    )
    if not (is_platform_admin or is_party_clinic_admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an admin of the viewing or origin clinic may revoke this grant",
        )

    if grant.revoked_at is None:
        grant.revoked_at = datetime.now(timezone.utc)
        grant.revoked_by_user_id = actor_id
        _audit(
            db,
            actor_id=actor_id,
            actor_role=role,
            action="cross_clinic_revoke",
            resource_id=grant.origin_patient_id,
            detail=f"grant={grant.id} by_clinic={caller_clinic_id}",
        )
        db.commit()
        logger.info("[xclinic] revoke: grant=%s actor=%s", grant.id, actor_id)

    return CrossClinicGrantOut.model_validate(grant)


class CrossClinicHistoryResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    origin_patient_id: int
    origin_clinic_id: int
    # The ORIGIN clinic's diagnosis, unchanged, so existing callers keep working.
    diagnosis: Optional[str] = None
    # v7 section 18: "The receiving doctor should see a coherent longitudinal
    # Patient 360 while RETAINING SOURCE PROVENANCE AND CONFLICT VISIBILITY.
    # Never silently overwrite one hospital's clinical fact with another
    # hospital's conflicting fact."
    #
    # `diagnosis` alone cannot express that. It shows one hospital's answer,
    # and a receiving doctor whose own record says something different has no
    # way to know the two disagree. This carries both, reconciled, with the
    # disagreement preserved rather than resolved.
    diagnosis_reconciliation: Optional[dict] = None
    diagnosis_conflict: bool = False
    rehab_plan_count: int = 0
    daily_log_count: int = 0
    rehab_progress_count: int = 0
    doctor_action_count: int = 0
    recent_plan_statuses: List[str] = Field(default_factory=list)


@router.get("/patient/{origin_patient_id}/history", response_model=CrossClinicHistoryResult)
def get_cross_clinic_history(
    origin_patient_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    caller_clinic_id: int = Depends(get_current_clinic_id),
):
    """Return a summary of the ORIGIN clinic's record for a granted patient.

    Gated on BOTH halves of v7 section 18, in this order:

      1. an ACTIVE cross_clinic_access grant binding the caller's clinic (as
         viewing clinic) to this origin patient -- the care relationship and
         authorisation;
      2. an ACTIVE organization_trust relationship from the origin clinic to
         the caller's clinic, permitting the `diagnoses` scope -- the
         requirement that both organisations be integrated, and that the
         disclosure stay minimum-necessary.

    Both fail closed with 403 BEFORE origin_clinic_read() is reached, so the
    RLS bypass is never entered unauthorised. The origin record is then read via
    origin_clinic_read(), which pins app.clinic_id to the ORIGIN clinic so RLS
    returns the origin rows (otherwise hidden under the caller's clinic).
    READ-ONLY.
    """
    _require_admin_or_doctor(current_user)

    # Authorisation: an active grant must bind caller_clinic -> origin_patient.
    grant = (
        db.query(CrossClinicAccess)
        .filter(
            CrossClinicAccess.viewing_clinic_id == caller_clinic_id,
            CrossClinicAccess.origin_patient_id == origin_patient_id,
            CrossClinicAccess.revoked_at.is_(None),
        )
        .first()
    )
    if not grant:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No active cross-clinic grant for this patient",
        )

    origin_clinic_id = grant.origin_clinic_id

    # v7 section 18: a doctor may read another hospital's record "ONLY WHEN BOTH
    # ORGANIZATIONS ARE INTEGRATED into UzCure AND the requesting clinician has a
    # valid care relationship and authorization/legal basis."
    #
    # The grant above is the second half -- an attributable, revocable
    # authorisation for one patient. This is the first half, which nothing
    # checked before: are these two organisations integrated at all, right now,
    # for this kind of information?
    #
    # A per-patient grant between organisations with no relationship is
    # authority nobody had standing to give. Enforcing it is safe because v1078
    # backfilled the relationships that existing grants already imply, so no
    # working access is refused -- only access between organisations that were
    # never integrated, or whose integration has since been suspended.
    trust = exchange_governance.active_trust(
        db,
        disclosing_clinic_id=origin_clinic_id,
        receiving_clinic_id=caller_clinic_id,
    )
    if trust is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "These organisations have no active integration relationship; "
                "cross-hospital access requires both to be integrated"
            ),
        )
    # Minimum-necessary: this endpoint discloses diagnosis and rehabilitation
    # history, so the relationship must actually permit that category.
    if SCOPE_DIAGNOSES not in set(trust.permitted_scopes or []):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The integration relationship does not permit diagnoses",
        )

    # Read the ORIGIN record under the origin clinic's RLS context (authorised).
    with origin_clinic_read(
        origin_clinic_id, audit_context=f"history user={get_user_id_as_int(current_user)}"
    ) as ro:
        patient = ro.query(Patient).filter(Patient.id == origin_patient_id).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Origin patient not found")

        plan_rows = (
            ro.query(RehabPlan)
            .filter(RehabPlan.patient_id == origin_patient_id)
            .order_by(RehabPlan.id.desc())
            .all()
        )
        plan_count = len(plan_rows)
        recent_statuses = [getattr(p, "status", None) for p in plan_rows[:5]]
        recent_statuses = [s for s in recent_statuses if s]

        log_count = ro.query(DailyLog).filter(DailyLog.patient_id == origin_patient_id).count()
        progress_count = (
            ro.query(RehabProgress).filter(RehabProgress.patient_id == origin_patient_id).count()
        )
        action_count = (
            ro.query(DoctorAction).filter(DoctorAction.patient_id == origin_patient_id).count()
        )
        diagnosis = getattr(patient, "diagnosis", None)

    # Compare the origin clinic's diagnosis with the CALLER's own record for the
    # same person. `grant.viewing_patient_id` is that record; reading it needs no
    # RLS bypass because it belongs to the caller's own clinic.
    #
    # Both values are the `diagnosis` field of one patient identity, which is the
    # governed equivalence rule section 76 requires before two facts may be
    # compared at all -- not a guess that two free-text strings mean the same
    # thing.
    facts: list[SourceFact] = []
    if diagnosis:
        facts.append(
            SourceFact(
                category="diagnoses",
                source_organization=f"clinic:{origin_clinic_id}",
                value=diagnosis,
                code="patient.diagnosis",
                code_system="uzcure/internal",
                display="diagnosis",
            )
        )
    if grant.viewing_patient_id:
        local = db.query(Patient).filter(Patient.id == grant.viewing_patient_id).first()
        local_diagnosis = getattr(local, "diagnosis", None) if local else None
        if local_diagnosis:
            facts.append(
                SourceFact(
                    category="diagnoses",
                    source_organization=f"clinic:{caller_clinic_id}",
                    value=local_diagnosis,
                    code="patient.diagnosis",
                    code_system="uzcure/internal",
                    display="diagnosis",
                )
            )

    reconciled = reconcile(facts) if facts else []
    diagnosis_entry = reconciled[0] if reconciled else None
    diagnosis_conflict = bool(diagnosis_entry and diagnosis_entry["is_conflict"])
    if diagnosis_conflict:
        # Surfaced at WARNING because an unresolved diagnosis disagreement
        # between two hospitals is a clinical safety signal, not bookkeeping.
        logger.warning(
            "cross_clinic_diagnosis_conflict origin_patient=%s origin_clinic=%s viewing_clinic=%s",
            origin_patient_id,
            origin_clinic_id,
            caller_clinic_id,
        )

    _audit(
        db,
        actor_id=get_user_id_as_int(current_user),
        actor_role=getattr(current_user, "role", None),
        action="cross_clinic_history_read",
        resource_id=origin_patient_id,
        detail=f"origin_clinic={origin_clinic_id} grant={grant.id}",
    )
    db.commit()

    return CrossClinicHistoryResult(
        origin_patient_id=origin_patient_id,
        origin_clinic_id=origin_clinic_id,
        diagnosis=diagnosis,
        diagnosis_reconciliation=diagnosis_entry,
        diagnosis_conflict=diagnosis_conflict,
        rehab_plan_count=plan_count,
        daily_log_count=log_count,
        rehab_progress_count=progress_count,
        doctor_action_count=action_count,
        recent_plan_statuses=recent_statuses,
    )
