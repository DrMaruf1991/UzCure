"""
Nurse Visits API - Patronage & Home Visit Management
"""

from fastapi import APIRouter, Depends, HTTPException
import sqlalchemy as sa
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict
from typing import Optional, List
from datetime import datetime, date, timezone
from enum import Enum
from app.db.database import get_db
from app.api.deps import get_current_user
from app.api.deps.patient_access import assert_patient_access
from app.api.deps.tenant import get_current_clinic_id
from app.models.nurse_visit import NurseVisit
from app.models.patient import Patient
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.caregiver import CaregiverLink, granted_caregiver_link_filter
from app.api.deps.tenant import DoctorClinicMembership
from app.core.messages import get_message, MessageKey

import logging

logger = logging.getLogger(__name__)

from app.schemas.responses import NurseVisitActionResponse

router = APIRouter()


class VisitType(str, Enum):
    MICRO_VISIT = "micro_visit"
    PATRONAGE = "patronage"
    HOME_REHAB = "home_rehab"


class VisitStatus(str, Enum):
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class VisitPriority(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class NurseVisitCreate(BaseModel):
    patient_id: int
    patient_name: str
    patient_address: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    visit_type: VisitType
    scheduled_date: date
    scheduled_time: str
    priority: VisitPriority = VisitPriority.MEDIUM
    notes: Optional[str] = None
    assigned_nurse: str


class NurseVisitUpdate(BaseModel):
    status: Optional[VisitStatus] = None
    outcome: Optional[str] = None
    vitals: Optional[dict] = None
    nurse_latitude: Optional[float] = None
    nurse_longitude: Optional[float] = None
    completed_at: Optional[datetime] = None


class NurseVisitResponse(BaseModel):
    id: int
    patient_id: int
    patient_name: str
    patient_address: str
    latitude: Optional[float]
    longitude: Optional[float]
    visit_type: str
    scheduled_date: date
    scheduled_time: str
    status: str
    priority: str
    notes: Optional[str]
    assigned_nurse: str
    outcome: Optional[str]
    vitals: Optional[dict]
    created_at: datetime
    completed_at: Optional[datetime]

    model_config = ConfigDict(from_attributes=True)


def _visit_access_filter(db: Session, current_user):
    """The single source of truth for which nurse-visits a user may SEE.

    Every route — list AND single-object (get/update/delete/start/complete/
    vitals/location) — is scoped through this filter, so no handler can reach a
    visit outside the caller's clinic/assignment. It is a read scope only:
    changing a visit additionally requires `_get_writable_visit`. Relying on RLS alone is unsafe:
    RLS on nurse_visits is fail-open, so a request that does not set the
    app.clinic_id GUC would leak every clinic's PHI. This application-level gate
    closes the cross-tenant IDOR/BOLA at the root regardless of RLS state.

    - nurse:        only visits assigned to them (FK link, or legacy name match
                    for rows not yet backfilled)
    - patient:      only their own visits
    - doctor:       only visits for patients linked via DoctorPatient
    - caregiver:    only visits for patients they hold an ACTIVE CaregiverLink to
    - clinic_admin: only visits for patients enrolled in a clinic where they hold
                    an active membership
    - admin:        unrestricted (platform super-admin)
    - ANY OTHER ROLE: DENIED.

    D-11 — WHY THIS ENDS IN ``sa.false()`` AND NOT ``sa.true()``.
    This function previously fell through to ``return sa.true()`` with the comment
    "admin sees all". It never checked for admin: every role that was not nurse /
    patient / doctor received UNRESTRICTED access. Proven on staging with two
    patients and two nurses — a caregiver linked only to patient 1 could read
    patient 2's visit, belonging to a different nurse:

        caregiver -> patient_ids [1, 2]   (expected [1])

    `reception`, `cashier` and any future role hit the same default. Because this
    gate is the single source of truth, the exposure covered the list endpoint AND
    every single-object handler (get/update/delete/start/complete/vitals/location).

    A default must deny. Unrestricted access is now an explicit, named decision for
    one role, so adding a role can no longer silently grant it PHI.
    """
    role = current_user.role
    if role == "nurse":
        # D-04: prefer the reliable FK link; fall back to the legacy name match for
        # any rows not yet backfilled (expand-then-contract, no breakage).
        return sa.or_(
            NurseVisit.assigned_nurse_user_id == current_user.id,
            sa.and_(
                NurseVisit.assigned_nurse_user_id.is_(None),
                NurseVisit.assigned_nurse == (current_user.full_name or str(current_user.id)),
            ),
        )
    if role == "patient":
        patient = db.query(Patient).filter(Patient.user_id == current_user.id).first()
        return NurseVisit.patient_id == patient.id if patient else sa.false()
    if role == "doctor":
        # ACTIVE assignments only. This filtered on `doctor_id` alone — no
        # clinic, no status, no episode — and a doctor discharged from a patient
        # could still read that patient's visit (reproduced live 2026-07-27:
        # nine ended assignments, GET /api/nurse-visits/ returned the visit).
        # Discharge is exactly where access must stop.
        accessible_patient_ids = [
            r.patient_id
            for r in db.query(DoctorPatient)
            .filter(active_assignment_filter(doctor_id=current_user.id))
            .all()
        ]
        return (
            NurseVisit.patient_id.in_(accessible_patient_ids)
            if accessible_patient_ids
            else sa.false()
        )
    if role == "caregiver":
        # Same rule the caregiver endpoints already enforce
        # (endpoints/caregivers.py my-patients): an ACTIVE, ACCEPTED link only, so a
        # revoked consent immediately removes visit access too and a pending
        # invitation grants none.
        linked_patient_ids = [
            r.patient_id
            for r in db.query(CaregiverLink)
            .filter(granted_caregiver_link_filter(caregiver_user_id=current_user.id))
            .all()
        ]
        return NurseVisit.patient_id.in_(linked_patient_ids) if linked_patient_ids else sa.false()

    if role == "clinic_admin":
        # Clinic-scoped, not unrestricted. NurseVisit carries no clinic_id, so scope
        # through the visit's patient. Preserves the oversight workflow while
        # stopping cross-clinic reads.
        clinic_ids = [
            m.clinic_id
            for m in db.query(DoctorClinicMembership)
            .filter(
                DoctorClinicMembership.doctor_user_id == current_user.id,
                DoctorClinicMembership.status == "active",
            )
            .all()
        ]
        if not clinic_ids:
            return sa.false()
        return NurseVisit.patient_id.in_(
            sa.select(Patient.id).where(Patient.clinic_id.in_(clinic_ids))
        )

    if role == "admin":
        # System admin: NO clinical read. A visit carries vitals, location and
        # the nurse's notes. Record administration (delete) resolves the row by
        # id inside _get_writable_visit(admin_may=True), outside this scope.
        return sa.false()

    # DENY BY DEFAULT (D-11). Previously `sa.true()`, which handed every unlisted
    # role — caregiver, clinic_admin, reception, cashier, anything added later —
    # unrestricted access to all patients' visits.
    return sa.false()


def _get_authorized_visit(db: Session, current_user, visit_id: int) -> NurseVisit:
    """Fetch a single visit the caller is entitled to, else 404.

    A cross-tenant id resolves to no row under the access filter, so it is
    indistinguishable from a non-existent id (404) — never a 403 that would
    confirm the row exists to an unauthorized caller.
    """
    visit = (
        db.query(NurseVisit)
        .filter(NurseVisit.id == visit_id, _visit_access_filter(db, current_user))
        .first()
    )
    if not visit:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.VISIT_NOT_FOUND))
    return visit


def _is_assigned_nurse(visit: NurseVisit, current_user) -> bool:
    """Whether the caller is the nurse this visit is assigned to.

    Same identity rule the nurse branch of the read filter uses (FK link, or the
    legacy name match for rows not yet backfilled), stated here on its own so a
    future widening of nurse READ scope (e.g. territorial) cannot silently widen
    who performs the visit.
    """
    if current_user.role != "nurse":
        return False
    if visit.assigned_nurse_user_id is not None:
        return visit.assigned_nurse_user_id == current_user.id
    return visit.assigned_nurse == (current_user.full_name or str(current_user.id))


def _get_writable_visit(
    db: Session, current_user, visit_id: int, *, admin_may: bool = False
) -> NurseVisit:
    """Fetch a visit the caller may CHANGE, else 404 (cannot see it) or 403.

    Seeing a visit is not performing it. `_visit_access_filter` is a READ scope
    that rightly includes the patient, the treating doctor, a linked caregiver
    and the clinic admin (the platform admin is refused). Every mutating handler used to
    authorise through it alone, so a caregiver could start a visit and record a
    heart rate into the canonical PatientVitalSign stream, a patient could
    cancel the nurse's visit and write its outcome, and a doctor could complete
    a visit assigned to the nurse (reproduced 2026-09-17, request
    backend-o3-nurse-visit-write-authorization).

    Write rule: the nurse the visit is assigned to. ``admin_may`` additionally
    admits the platform admin for record administration (delete) only — an
    operator never documents clinical care. A caller who cannot read the visit
    gets 404 as before; a reader who may not write gets 403 (existence is
    already known to them, so 403 discloses nothing).
    """
    if admin_may and current_user.role == "admin":
        # Record administration only: the row is located by id, outside the
        # clinical read scope (which refuses the admin), and handed back to be
        # deleted. The delete route returns no clinical content.
        visit = db.query(NurseVisit).filter(NurseVisit.id == visit_id).first()
        if not visit:
            raise HTTPException(status_code=404, detail=get_message(MessageKey.VISIT_NOT_FOUND))
        return visit
    visit = _get_authorized_visit(db, current_user, visit_id)
    if _is_assigned_nurse(visit, current_user):
        return visit
    raise HTTPException(
        status_code=403, detail="Only the nurse assigned to this visit may change it"
    )


# Roles that schedule nurse visits. The patient and the caregiver read visits
# but do not put them on a nurse's schedule; each role below is additionally
# bound to the patient by assert_patient_access.
VISIT_SCHEDULING_ROLES = frozenset({"nurse", "gp", "doctor", "clinic_admin", "admin"})


@router.get("/", response_model=List[NurseVisitResponse])
def get_visits(
    status: Optional[str] = None,
    date_filter: Optional[date] = None,
    nurse: Optional[str] = None,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Role-based scoping through the shared access gate (same rule the
    # single-object handlers use), so list and item views can never diverge.
    query = db.query(NurseVisit).filter(_visit_access_filter(db, current_user))
    if status:
        query = query.filter(NurseVisit.status == status)
    if date_filter:
        query = query.filter(NurseVisit.scheduled_date == date_filter)
    if nurse:
        query = query.filter(NurseVisit.assigned_nurse == nurse)
    return query.order_by(NurseVisit.scheduled_date, NurseVisit.scheduled_time).all()


@router.post("/", response_model=NurseVisitResponse)
def create_visit(
    visit: NurseVisitCreate,
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    # THE ONLY HANDLER IN THIS FILE THAT NEVER CHECKED ITS TARGET.
    #
    # `patient_id` arrives in the request body and was written straight to the
    # row. Every sibling handler goes through the default-deny read filter
    # below; this one did not, so an authenticated principal of any role could
    # bind a visit to a patient in another clinic -- and because the nurse read
    # filter keys on `assigned_nurse_user_id`, that row then falls inside the
    # creator's own authorized read set.
    #
    # Uses the same role-aware guard the rest of the codebase uses, so nurse,
    # doctor, caregiver, clinic_admin and admin keep their existing rules
    # rather than a fifth local reimplementation.
    if current_user.role not in VISIT_SCHEDULING_ROLES:
        raise HTTPException(status_code=403, detail="Nurse visits are scheduled by the care team")
    assert_patient_access(db, current_user, visit.patient_id, clinic_id)

    # D-04: resolve the assigned nurse to a real user (by canonical name hash, role
    # nurse) so the visit carries the reliable FK. Falls back to name-only if no match.
    assigned_uid = None
    if visit.assigned_nurse:
        try:
            from app.core.encryption import hash_field
            from app.models.user import User

            nurse_user = (
                db.query(User)
                .filter(
                    User.full_name_hash == hash_field(visit.assigned_nurse),
                    User.role == "nurse",
                )
                .order_by(User.id)
                .first()
            )
            if nurse_user:
                assigned_uid = nurse_user.id
        except Exception:
            assigned_uid = None

    db_visit = NurseVisit(
        patient_id=visit.patient_id,
        patient_name=visit.patient_name,
        patient_address=visit.patient_address,
        latitude=visit.latitude,
        longitude=visit.longitude,
        visit_type=visit.visit_type.value,
        scheduled_date=visit.scheduled_date,
        scheduled_time=visit.scheduled_time,
        priority=visit.priority.value,
        notes=visit.notes,
        assigned_nurse=visit.assigned_nurse,
        assigned_nurse_user_id=assigned_uid,
        status="scheduled",
    )
    db.add(db_visit)
    db.commit()
    db.refresh(db_visit)
    return db_visit


@router.get("/{visit_id}", response_model=NurseVisitResponse)
def get_visit(visit_id: int, current_user=Depends(get_current_user), db: Session = Depends(get_db)):
    return _get_authorized_visit(db, current_user, visit_id)


@router.patch("/{visit_id}", response_model=NurseVisitResponse)
def update_visit(
    visit_id: int,
    update: NurseVisitUpdate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    visit = _get_writable_visit(db, current_user, visit_id)

    update_data = update.dict(exclude_unset=True)
    if "status" in update_data and update_data["status"]:
        update_data["status"] = update_data["status"].value

    for key, value in update_data.items():
        setattr(visit, key, value)

    db.commit()
    db.refresh(visit)
    return visit


@router.delete("/{visit_id}", response_model=NurseVisitActionResponse)
def delete_visit(
    visit_id: int, current_user=Depends(get_current_user), db: Session = Depends(get_db)
):
    visit = _get_writable_visit(db, current_user, visit_id, admin_may=True)
    db.delete(visit)
    db.commit()
    return {"message": "Visit deleted"}


@router.post("/{visit_id}/start", response_model=NurseVisitActionResponse)
def start_visit(
    visit_id: int, current_user=Depends(get_current_user), db: Session = Depends(get_db)
):
    visit = _get_writable_visit(db, current_user, visit_id)
    visit.status = "in_progress"
    visit.started_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(visit)
    return {"message": "Visit started", "visit_id": visit.id, "status": visit.status}


@router.post("/{visit_id}/complete", response_model=NurseVisitActionResponse)
def complete_visit(
    visit_id: int, current_user=Depends(get_current_user), db: Session = Depends(get_db)
):
    visit = _get_writable_visit(db, current_user, visit_id)
    visit.status = "completed"
    visit.completed_at = datetime.now(timezone.utc)
    visit.outcome = "Visit completed successfully"
    db.commit()
    db.refresh(visit)
    return {"message": "Visit completed", "visit_id": visit.id, "status": visit.status}


class VitalsInput(BaseModel):
    blood_pressure: Optional[str] = None
    heart_rate: Optional[int] = None
    temperature: Optional[float] = None
    oxygen_saturation: Optional[int] = None
    pain_level: Optional[int] = None
    notes: Optional[str] = None


@router.post("/{visit_id}/vitals", response_model=NurseVisitActionResponse)
def record_vitals(
    visit_id: int,
    vitals: VitalsInput,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    visit = _get_writable_visit(db, current_user, visit_id)
    vitals_payload = vitals.model_dump(exclude_none=True)

    visit.vitals = vitals_payload
    visit.outcome = f"Vitals recorded: {vitals_payload}"

    # FIX-21 (DEAD-07): Sync nurse vitals to PatientVitalSign table.
    # Previously: vitals stored ONLY as JSON blob on NurseVisit.
    # PatientVitalSign table was permanently empty.
    # Fix #4 loads from PatientVitalSign for safety gate — needs data.
    from app.models.patient_vital_sign import PatientVitalSign

    _sys_bp, _dia_bp = None, None
    if vitals.blood_pressure and "/" in str(vitals.blood_pressure):
        _bp_parts = str(vitals.blood_pressure).split("/")
        try:
            _sys_bp = int(_bp_parts[0].strip())
            _dia_bp = int(_bp_parts[1].strip())
        except (ValueError, IndexError):
            pass  # Unparseable BP string — store other vitals anyway
    _vital_record = PatientVitalSign(
        patient_id=visit.patient_id,
        recorded_by=current_user.id,
        systolic_bp=_sys_bp,
        diastolic_bp=_dia_bp,
        heart_rate=vitals.heart_rate,
        temperature=vitals.temperature,
        spo2=vitals.oxygen_saturation,
        notes=vitals.notes,
        is_resting=True,
    )
    db.add(_vital_record)
    logger.info(
        f"[NurseVisit] FIX-21: Synced vitals to PatientVitalSign for patient {visit.patient_id}: "
        f"BP={_sys_bp}/{_dia_bp}, HR={vitals.heart_rate}, SpO2={vitals.oxygen_saturation}, Temp={vitals.temperature}"
    )

    db.commit()

    # Stored, then judged only against the doctor's ranges (D6, 2026-10-24):
    # outside one, the assigned doctors get a notice. The response carries no flags.
    from app.services import vital_alerts

    vital_alerts.evaluate_reading(db, _vital_record, None)
    return {"message": "Vitals recorded", "visit_id": visit.id}


class LocationInput(BaseModel):
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    address: Optional[str] = None


@router.post("/{visit_id}/location", response_model=NurseVisitActionResponse)
def update_location(
    visit_id: int,
    location: LocationInput,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    visit = _get_writable_visit(db, current_user, visit_id)
    if location.latitude is not None:
        visit.nurse_latitude = location.latitude
    if location.longitude is not None:
        visit.nurse_longitude = location.longitude
    if location.address:
        visit.patient_address = location.address
    db.commit()
    return {"message": "Location updated", "visit_id": visit.id}
