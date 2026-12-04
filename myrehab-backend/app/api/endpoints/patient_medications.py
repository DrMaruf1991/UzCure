"""
Patient Medications CRUD API
==============================
Structured per-patient medication rows. Drug-property metadata
(rehab risk, monitoring, affects_*) lives in `medication_rules`,
NOT here (see migration v950).
"""

import logging
from typing import Any, Literal, Optional, List

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from datetime import date, datetime, timezone

from app.core.exception_handler import AppException
from app.core.messages import MessageKey
from app.db.database import get_db
from app.schemas.responses import GenericEndpointResponse
from app.api.deps import get_current_user, get_current_clinic_id, require_verified_doctor
from app.api.deps.patient_access import assert_not_system_admin
from app.models.patient_medication import PatientMedication
from app.models.medication_intake_log import MedicationIntakeLog
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.user import User
from app.services.medication_schedule import (
    CLINIC_TZ,
    MedicationSlotStatus,
    PRE_WINDOW_MIN,
    activate_medication_course,
    configure_medication_schedule,
    medication_active_on,
    medication_is_as_needed,
    medication_schedule_requires_configuration,
    medication_slots_on,
    resolve_dose_times,
    slot_local_date,
    slot_status,
    slot_to_datetime,
)
from datetime import timedelta as _timedelta

logger = logging.getLogger(__name__)
router = APIRouter()


def _notify_patient_medication_event(
    db: Session,
    *,
    event_type: str,
    patient_id: int,
    drug_label: str,
) -> None:
    """Side-effect notify after a PatientMedication CRUD commit.

    Never raises — failures are logged so the calling transaction is not
    rolled back if the router has a transient issue.
    """
    try:
        from app.services.notification_router import notify

        titles = {
            "medication_added": "Yangi dori qo'shildi",
            "medication_changed": "Doringiz yangilandi",
            "medication_deactivated": "Dori to'xtatildi",
        }
        notify(
            db,
            event_type,
            patient_id=patient_id,
            title=titles.get(event_type, "Dori yangilandi"),
            body=drug_label,
            reference_type="patient_medication",
            reference_id=None,
        )
    except Exception:
        logger.exception(
            "[patient_medications] notify %s failed patient=%s drug=%s",
            event_type,
            patient_id,
            drug_label,
        )


class MedicationCreate(BaseModel):
    drug_name: str = Field(..., min_length=1, max_length=200)
    drug_generic_name: Optional[str] = Field(None, max_length=200)
    drug_class: Optional[str] = Field(None, max_length=100)
    dose: Optional[str] = Field(None, max_length=100)
    frequency: Optional[str] = Field(None, max_length=100)
    route: Optional[str] = Field(None, max_length=50)
    intended_indication: Optional[str] = Field(None, max_length=200)
    dose_times: Optional[List[str]] = Field(None, description="HH:MM slots")
    notes: Optional[str] = Field(None, max_length=1000)


class MedicationScheduleUpdate(BaseModel):
    """Doctor-only payload for editing AI-suggested schedule."""

    dose: Optional[str] = Field(None, max_length=100)
    dose_times: Optional[List[str]] = Field(None, description="HH:MM slots")
    notes: Optional[str] = Field(None, max_length=1000)
    frequency: Optional[str] = Field(None, max_length=100)
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    course_is_ongoing: Optional[bool] = None


class MedicationSlot(BaseModel):
    slot: str
    status: MedicationSlotStatus
    taken_at: Optional[str] = None


class MedicationResponse(BaseModel):
    id: int
    patient_id: int
    drug_name: str
    drug_generic_name: Optional[str] = None
    drug_class: Optional[str] = None
    dose: Optional[str] = None
    frequency: Optional[str] = None
    route: Optional[str] = None
    intended_indication: Optional[str] = None
    indication_status: Optional[str] = None
    is_active: bool = True
    source: str = "doctor"
    reconciliation_status: str = "reconciled"
    entered_by: Optional[int] = None
    dose_times: List[str] = Field(default_factory=list)
    schedule_requires_configuration: bool = False
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    schedule_source: Optional[dict[str, Any]] = None
    notes: Optional[str] = None
    slots_today: List[MedicationSlot] = Field(default_factory=list)
    is_taken_today: bool = False
    last_taken_at: Optional[str] = None
    model_config = {"from_attributes": True}


class MedicationListResponse(BaseModel):
    patient_id: int
    total: int
    active_count: int
    taken_today_count: int
    total_doses_today: int
    medications: List[MedicationResponse]


class PatientMedicationItem(BaseModel):
    """Slim, patient-safe medication item. Clinical reasoning fields
    (intended_indication, indication_status, notes, entered_by) are omitted
    so doctor-only safety notes never leak to the patient UI."""

    id: int
    patient_id: int
    drug_name: str
    drug_generic_name: Optional[str] = None
    dose: Optional[str] = None
    frequency: Optional[str] = None
    route: Optional[str] = None
    is_active: bool = True
    dose_times: List[str] = Field(default_factory=list)
    schedule_requires_configuration: bool = False
    slots_today: List[MedicationSlot] = Field(default_factory=list)
    is_taken_today: bool = False
    last_taken_at: Optional[str] = None
    model_config = {"from_attributes": True}


class PatientMedicationListResponse(BaseModel):
    patient_id: int
    total: int
    active_count: int
    taken_today_count: int
    total_doses_today: int
    medications: List[PatientMedicationItem]


class IntakeLogResponse(BaseModel):
    id: int
    medication_id: int
    slot: str
    taken_at: str
    status: Literal["taken", "skipped"]


_ACTIVE_ENROLLMENT_STATES = ("active", "enrolled", "in_treatment", "intake_complete")


def _get_self_patient(db: Session, user: User, clinic_id: int) -> Optional[Patient]:
    enrollment = getattr(user, "current_patient_enrollment", None)
    if isinstance(enrollment, Patient) and enrollment.clinic_id == clinic_id:
        return enrollment
    return (
        db.query(Patient)
        .filter(
            Patient.user_id == user.id,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status.in_(_ACTIVE_ENROLLMENT_STATES),
        )
        .first()
    )


def _assert_patient_in_clinic(db: Session, patient_id: int, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient)
        .filter(
            Patient.id == patient_id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    return patient


def _check_patient_view_access(db: Session, patient_id: int, user: User, clinic_id: int) -> None:
    # A medication list is clinical content; system administration reads none of it.
    assert_not_system_admin(user)
    if user.role == "patient":
        patient = _get_self_patient(db, user, clinic_id)
        if patient and patient.id == patient_id:
            return
        raise HTTPException(status_code=403, detail="You are not assigned to this patient")
    assignment = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(doctor_id=user.id, patient_id=patient_id, clinic_id=clinic_id),
        )
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=403, detail="You are not assigned to this patient")


def _check_patient_manage_access(db: Session, patient_id: int, user: User, clinic_id: int) -> None:
    # Medication creation, schedule changes, deactivation, and reconciliation
    # are clinical decisions. Operational/system administration authority is
    # deliberately not clinical prescribing authority.
    if user.role != "doctor":
        raise HTTPException(status_code=403, detail="Verified doctor access required")
    assignment = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(doctor_id=user.id, patient_id=patient_id, clinic_id=clinic_id),
        )
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=403, detail="You are not assigned to this patient")


def _resolved_slots(med: PatientMedication) -> List[str]:
    return resolve_dose_times(med.dose_times, med.frequency)


def _configure_schedule(med: PatientMedication, payload: BaseModel, doctor_id: int) -> None:
    keys = {"dose_times", "frequency", "start_date", "end_date", "course_is_ongoing"}
    changes = {key: getattr(payload, key) for key in payload.model_fields_set & keys}
    try:
        configure_medication_schedule(med, changes, doctor_id=doctor_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _assert_schedulable(
    meds: List[PatientMedication], *, acknowledged: bool, doctor_id: int
) -> None:
    """Refuse to activate a medication whose schedule cannot resolve.

    An active medication with no resolvable clocks and no PRN wording is inert:
    `medication_slots_on` returns [], so no reminder fires, the patient's screen
    shows no dose, and `/take` rejects every slot. It looks prescribed and is
    unreachable. Observed on staging 2026-09-22 — a plan's Metformin ("twice
    daily", no clocks) confirmed straight through reconciliation into exactly
    that state. PRN is not this: it is deliberately clock-free, and
    `medication_schedule_requires_configuration` already exempts it.

    ``acknowledged`` is not a convenience flag. Reconciliation is also a SAFETY
    act: only an active row reaches `known_medications`, which is what the next
    plan's drug-interaction reasoning reads (`patient_repo`, `is_active` only).
    Refusing outright would keep a drug the patient really takes invisible to
    interaction checking because nobody had typed its clock times yet — a worse
    failure than the inert row. So the doctor may still activate an
    unschedulable medication, but must say so, and the decision is logged.

    Call AFTER `activate_medication_course`, which supplies the `start_date` an
    N-day interval needs to be anchored. Nothing is committed before this
    raises, so a rejected batch activates nothing.
    """
    blocked = [m for m in meds if medication_schedule_requires_configuration(m)]
    if not blocked:
        return
    if acknowledged:
        logger.warning(
            "[Meds] Activated %d medication(s) with no resolvable schedule "
            "(acknowledged) med_ids=%s by user=%s",
            len(blocked),
            [m.id for m in blocked],
            doctor_id,
        )
        return
    # Identifiers only. The error message is logged verbatim, and a drug name
    # against a patient is PHI — the caller already holds the pending list and
    # can resolve these ids to names on its own side.
    raise AppException.unprocessable(
        MessageKey.MEDICATION_SCHEDULE_REQUIRES_CONFIGURATION,
        details=[m.id for m in blocked],
    )


def _to_response(
    med: PatientMedication,
    *,
    last_taken_at: Optional[datetime] = None,
    is_taken_today: bool = False,
    slots_today: Optional[List[MedicationSlot]] = None,
) -> dict:
    return {
        "id": med.id,
        "patient_id": med.patient_id,
        "drug_name": med.drug_name,
        "drug_generic_name": med.drug_generic_name,
        "drug_class": med.drug_class,
        "dose": med.dose,
        "frequency": med.frequency,
        "route": med.route,
        "intended_indication": med.intended_indication,
        "indication_status": med.indication_status,
        "is_active": med.is_active,
        "source": med.source,
        "reconciliation_status": med.reconciliation_status,
        "entered_by": med.entered_by,
        "dose_times": _resolved_slots(med),
        "schedule_requires_configuration": medication_schedule_requires_configuration(med),
        "start_date": med.start_date,
        "end_date": med.end_date,
        "schedule_source": (med.schedule_source_json or {}).get("source")
        if isinstance(med.schedule_source_json, dict)
        else None,
        "notes": med.notes,
        "slots_today": [s.model_dump() for s in (slots_today or [])],
        "is_taken_today": is_taken_today,
        "last_taken_at": last_taken_at.isoformat() if last_taken_at else None,
    }


def _to_patient_response(
    med: PatientMedication,
    *,
    last_taken_at: Optional[datetime] = None,
    is_taken_today: bool = False,
    slots_today: Optional[List[MedicationSlot]] = None,
) -> dict:
    # Defense-in-depth: never assemble doctor-only clinical fields
    # (notes, entered_by, indication_status, intended_indication, drug_class)
    # on the patient-facing path. response_model strips extras today but the
    # safer contract is to not build them in the first place.
    return {
        "id": med.id,
        "patient_id": med.patient_id,
        "drug_name": med.drug_name,
        "drug_generic_name": med.drug_generic_name,
        "dose": med.dose,
        "frequency": med.frequency,
        "route": med.route,
        "is_active": med.is_active,
        "dose_times": _resolved_slots(med),
        "schedule_requires_configuration": medication_schedule_requires_configuration(med),
        "slots_today": [s.model_dump() for s in (slots_today or [])],
        "is_taken_today": is_taken_today,
        "last_taken_at": last_taken_at.isoformat() if last_taken_at else None,
    }


def _intake_summary_for_meds(
    db: Session, medication_ids: List[int], today: date
) -> dict[int, dict]:
    if not medication_ids:
        return {}
    logs = (
        db.query(MedicationIntakeLog)
        .filter(
            MedicationIntakeLog.medication_id.in_(medication_ids),
            MedicationIntakeLog.intake_date >= today - _timedelta(days=30),
        )
        .all()
    )
    summary: dict[int, dict] = {}
    for log in logs:
        med_id = log.medication_id
        entry = summary.setdefault(
            med_id,
            {
                "is_taken_today": False,
                "last_taken_at": None,
                "today_slots": {},
                "today_skipped": set(),
            },
        )
        is_taken = (log.status or "taken") == "taken"
        if log.intake_date == today and log.slot:
            if is_taken:
                entry["today_slots"][log.slot] = log.taken_at
                entry["is_taken_today"] = True
            else:
                entry["today_skipped"].add(log.slot)
        elif log.intake_date == today and is_taken:
            entry["is_taken_today"] = True
        if is_taken and (
            not entry["last_taken_at"] or (log.taken_at and log.taken_at > entry["last_taken_at"])
        ):
            entry["last_taken_at"] = log.taken_at
    return summary


def _build_slots_today(
    slots: List[str],
    today: date,
    taken_map: dict[str, datetime],
    skipped_set: Optional[set[str]] = None,
) -> List[MedicationSlot]:
    skipped_set = skipped_set or set()
    out: List[MedicationSlot] = []
    for s in slots:
        taken_at = taken_map.get(s)
        status = slot_status(
            s,
            today,
            already_taken=taken_at is not None,
            already_skipped=s in skipped_set,
        )
        out.append(
            MedicationSlot(
                slot=s,
                status=status,
                taken_at=taken_at.isoformat() if taken_at else None,
            )
        )
    return out


@router.post("/{patient_id}", response_model=MedicationResponse, status_code=201)
def create_medication(
    patient_id: int,
    data: MedicationCreate,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Record a patient medication."""
    _check_patient_manage_access(db, patient_id, current_user, clinic_id)
    resolved = resolve_dose_times(data.dose_times, data.frequency)
    med = PatientMedication(
        patient_id=patient_id,
        clinic_id=clinic_id,
        entered_by=current_user.id,
        drug_name=data.drug_name,
        medication_name=data.drug_name,
        drug_generic_name=data.drug_generic_name,
        drug_class=data.drug_class,
        dose=data.dose,
        frequency=data.frequency,
        route=data.route,
        intended_indication=data.intended_indication,
        dose_times=resolved,
        notes=data.notes,
    )
    db.add(med)
    db.commit()
    db.refresh(med)
    logger.info("[Meds] Created med_id=%s patient_id=%s", med.id, patient_id)
    _notify_patient_medication_event(
        db,
        event_type="medication_added",
        patient_id=patient_id,
        drug_label=f"{med.drug_name} {med.dose or ''}".strip(),
    )
    # Scan combined active meds for DDI pairs — fire one doctor notification
    # per newly-detected interaction (24h dedup keeps repeat adds quiet).
    return _to_response(med)


@router.get("/my", response_model=PatientMedicationListResponse)
def get_my_medications(
    active_only: bool = Query(True, description="Only active medications"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient views their own medications using JWT-derived identity."""
    if current_user.role != "patient":
        raise HTTPException(status_code=403, detail="Only patients can access this endpoint")
    patient = _get_self_patient(db, current_user, clinic_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    return _list_medications_for_patient(
        db, patient.id, clinic_id, active_only, for_patient_view=True
    )


@router.get("/{patient_id}", response_model=MedicationListResponse)
def get_patient_medications(
    patient_id: int,
    active_only: bool = Query(True, description="Only active medications"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get patient medications scoped to the active clinic."""
    _check_patient_view_access(db, patient_id, current_user, clinic_id)
    return _list_medications_for_patient(db, patient_id, clinic_id, active_only)


def _list_medications_for_patient(
    db: Session,
    patient_id: int,
    clinic_id: int,
    active_only: bool,
    *,
    for_patient_view: bool = False,
) -> dict:
    query = db.query(PatientMedication).filter(
        PatientMedication.patient_id == patient_id,
        PatientMedication.clinic_id == clinic_id,
    )
    if active_only:
        query = query.filter(PatientMedication.is_active.is_(True))
    meds = query.order_by(PatientMedication.created_at.desc()).all()
    today = slot_local_date()
    summary = _intake_summary_for_meds(db, [m.id for m in meds], today)
    items = []
    taken_today_count = 0
    total_doses_today = 0
    for m in meds:
        info = summary.get(
            m.id,
            {
                "is_taken_today": False,
                "last_taken_at": None,
                "today_slots": {},
                "today_skipped": set(),
            },
        )
        slots = medication_slots_on(m, today)
        if m.is_active:
            total_doses_today += len(slots)
        taken_today_count += sum(1 for s in slots if info["today_slots"].get(s) is not None)
        slots_today = _build_slots_today(
            slots,
            today,
            info["today_slots"],
            info["today_skipped"],
        )
        builder = _to_patient_response if for_patient_view else _to_response
        items.append(
            builder(
                m,
                last_taken_at=info["last_taken_at"],
                is_taken_today=info["is_taken_today"],
                slots_today=slots_today,
            )
        )
    return {
        "patient_id": patient_id,
        "total": len(meds),
        "active_count": sum(1 for m in meds if m.is_active),
        "taken_today_count": taken_today_count,
        "total_doses_today": total_doses_today,
        "medications": items,
    }


@router.put("/{patient_id}/{med_id}", response_model=MedicationResponse)
def update_medication(
    patient_id: int,
    med_id: int,
    data: MedicationCreate,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update medication details."""
    _check_patient_manage_access(db, patient_id, current_user, clinic_id)
    med = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.id == med_id,
            PatientMedication.patient_id == patient_id,
            PatientMedication.clinic_id == clinic_id,
        )
        .first()
    )
    if not med:
        raise HTTPException(status_code=404, detail="Medication not found")
    _configure_schedule(med, data, current_user.id)
    for field in (
        "drug_name",
        "drug_generic_name",
        "drug_class",
        "dose",
        "route",
        "intended_indication",
        "notes",
    ):
        setattr(med, field, getattr(data, field))
    db.commit()
    db.refresh(med)
    logger.info("[Meds] Updated med_id=%s patient_id=%s", med_id, patient_id)
    _notify_patient_medication_event(
        db,
        event_type="medication_changed",
        patient_id=patient_id,
        drug_label=f"{med.drug_name} {med.dose or ''}".strip(),
    )
    return _to_response(med)


@router.post("/{med_id}/take", response_model=IntakeLogResponse, status_code=201)
def take_medication(
    med_id: int,
    slot: Optional[str] = Query(
        None,
        description="HH:MM slot the patient is fulfilling. Omit for an as-needed (PRN) medication.",
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient logs a dose.

    For a scheduled medication, validates:
      - `slot` is among the medication's resolved dose_times
      - current time ≥ slot − PRE_WINDOW_MIN (no pre-take)
      - no existing intake for (med, today, slot) — DB uniq guards races

    For an as-needed (PRN) medication there is no slot to name: the condition,
    not the clock, is what triggers the dose. `slot` is omitted and the intake
    is stamped with the minute it happened. That keeps one row per event under
    the existing (medication, date, slot) uniqueness — several PRN doses a day
    are expected, and the only collision left is a double-tap inside the same
    minute, which is the one repeat worth rejecting.
    """
    if current_user.role != "patient":
        raise HTTPException(status_code=403, detail="Only patients can log intake")
    patient = _get_self_patient(db, current_user, clinic_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    med = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.id == med_id,
            PatientMedication.patient_id == patient.id,
            PatientMedication.clinic_id == clinic_id,
            PatientMedication.is_active.is_(True),
        )
        .first()
    )
    if not med:
        raise HTTPException(status_code=404, detail="Medication not found")

    today = slot_local_date()
    now = datetime.now(CLINIC_TZ)
    as_needed_dose = slot is None

    if as_needed_dose:
        if not medication_is_as_needed(med):
            raise HTTPException(
                status_code=422,
                detail="slot is required for a scheduled medication",
            )
        if not medication_active_on(med, today):
            # PRN skips `medication_slots_on`, so the course window it enforces
            # has to be applied here: a finished or not-yet-started course is
            # not takeable just because nobody deactivated the row.
            raise HTTPException(
                status_code=422, detail="This medication's course is not running today"
            )
        # The dose's own minute becomes its slot: there is no scheduled time to
        # fulfil, and no window to be early for.
        slot = now.strftime("%H:%M")
    else:
        slots = medication_slots_on(med, today)
        if slot not in slots:
            raise HTTPException(
                status_code=422, detail="Slot is not part of this medication's schedule"
            )
        target = slot_to_datetime(slot, today)
        earliest = target - _timedelta(minutes=PRE_WINDOW_MIN)
        if now < earliest:
            raise HTTPException(
                status_code=422, detail="Too early — wait until the dose window opens"
            )

    existing = (
        db.query(MedicationIntakeLog)
        .filter(
            MedicationIntakeLog.medication_id == med.id,
            MedicationIntakeLog.intake_date == today,
            MedicationIntakeLog.slot == slot,
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=409,
            detail=(
                "Already logged a dose this minute"
                if as_needed_dose
                else "Already logged for this slot"
            ),
        )

    log = MedicationIntakeLog(
        medication_id=med.id,
        patient_id=patient.id,
        clinic_id=clinic_id,
        slot=slot,
        intake_date=today,
        taken_at=now,
        status="taken",
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    logger.info(
        "[Meds] Logged intake med_id=%s patient_id=%s slot=%s",
        med.id,
        patient.id,
        slot,
    )
    return IntakeLogResponse(
        id=log.id,
        medication_id=log.medication_id,
        slot=log.slot,
        taken_at=log.taken_at.isoformat(),
        status="taken",
    )


@router.post("/{med_id}/skip", response_model=IntakeLogResponse, status_code=201)
def skip_medication(
    med_id: int,
    slot: str = Query(..., description="HH:MM slot the patient is skipping"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient marks a dose as deliberately skipped.

    Validates:
      - `slot` is among the medication's resolved dose_times
      - current time ≥ slot − PRE_WINDOW_MIN (no pre-skip)
      - no existing intake for (med, today, slot)
    """
    if current_user.role != "patient":
        raise HTTPException(status_code=403, detail="Only patients can log intake")
    patient = _get_self_patient(db, current_user, clinic_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    med = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.id == med_id,
            PatientMedication.patient_id == patient.id,
            PatientMedication.clinic_id == clinic_id,
            PatientMedication.is_active.is_(True),
        )
        .first()
    )
    if not med:
        raise HTTPException(status_code=404, detail="Medication not found")

    today = slot_local_date()
    slots = medication_slots_on(med, today)
    if slot not in slots:
        raise HTTPException(
            status_code=422, detail="Slot is not part of this medication's schedule"
        )

    now = datetime.now(CLINIC_TZ)
    target = slot_to_datetime(slot, today)
    earliest = target - _timedelta(minutes=PRE_WINDOW_MIN)
    if now < earliest:
        raise HTTPException(status_code=422, detail="Too early — wait until the dose window opens")

    existing = (
        db.query(MedicationIntakeLog)
        .filter(
            MedicationIntakeLog.medication_id == med.id,
            MedicationIntakeLog.intake_date == today,
            MedicationIntakeLog.slot == slot,
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail="Already logged for this slot")

    log = MedicationIntakeLog(
        medication_id=med.id,
        patient_id=patient.id,
        clinic_id=clinic_id,
        slot=slot,
        intake_date=today,
        taken_at=now,
        status="skipped",
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    logger.info(
        "[Meds] Skipped med_id=%s patient_id=%s slot=%s",
        med.id,
        patient.id,
        slot,
    )
    return IntakeLogResponse(
        id=log.id,
        medication_id=log.medication_id,
        slot=log.slot,
        taken_at=log.taken_at.isoformat(),
        status="skipped",
    )


@router.patch("/{patient_id}/{med_id}/schedule", response_model=MedicationResponse)
def update_medication_schedule(
    patient_id: int,
    med_id: int,
    payload: MedicationScheduleUpdate,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Doctor edits AI-suggested dose / times / notes for a single med."""
    if current_user.role != "doctor":
        raise HTTPException(status_code=403, detail="Only doctors can edit medication schedule")
    _check_patient_manage_access(db, patient_id, current_user, clinic_id)
    med = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.id == med_id,
            PatientMedication.patient_id == patient_id,
            PatientMedication.clinic_id == clinic_id,
        )
        .first()
    )
    if not med:
        raise HTTPException(status_code=404, detail="Medication not found")
    if payload.dose is not None:
        med.dose = payload.dose
    _configure_schedule(med, payload, current_user.id)
    if payload.notes is not None:
        med.notes = payload.notes
    db.commit()
    db.refresh(med)
    logger.info(
        "[Meds] Doctor=%s edited schedule med_id=%s patient_id=%s",
        current_user.id,
        med.id,
        patient_id,
    )

    try:
        from app.services.notification_router import notify

        notify(
            db,
            "medication_changed",
            patient_id=patient_id,
            template_key="medication_schedule_changed",
            template_params={"drug_name": med.drug_name or ""},
            reference_type="patient_medication",
            reference_id=med.id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request itself still succeeds -- failing the patient's action because a notification could not be sent would be worse -- but the failure is no longer silent.
        logger.exception("notification dispatch failed")

    return _to_response(med)


@router.patch(
    "/{patient_id}/{med_id}/deactivate", status_code=200, response_model=GenericEndpointResponse
)
def deactivate_medication(
    patient_id: int,
    med_id: int,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Mark medication as inactive (discontinued)."""
    _check_patient_manage_access(db, patient_id, current_user, clinic_id)
    med = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.id == med_id,
            PatientMedication.patient_id == patient_id,
            PatientMedication.clinic_id == clinic_id,
        )
        .first()
    )
    if not med:
        raise HTTPException(status_code=404, detail="Medication not found")
    med.is_active = False
    db.commit()
    logger.info("[Meds] Deactivated med_id=%s patient_id=%s", med_id, patient_id)
    _notify_patient_medication_event(
        db,
        event_type="medication_deactivated",
        patient_id=patient_id,
        drug_label=med.drug_name or "",
    )
    return {"message": "Medication deactivated", "id": med_id}


# ---------------------------------------------------------------------------
# Medication reconciliation gate
# ---------------------------------------------------------------------------
# An AI-generated plan proposes a medication_schedule. Those rows are persisted
# as source='ai_plan', reconciliation_status='pending', is_active=False so they
# do NOT silently become the patient's authoritative active-medication record
# (which drives reminders AND the `known_medications` fed into the next plan's
# drug-interaction / safety reasoning). A doctor must reconcile each one:
#   - confirm -> is_active=True, reconciliation_status='reconciled' (optionally
#               editing dose / frequency / instructions first)
#   - reject  -> is_active=False, reconciliation_status='rejected'
# Only after confirmation does the medication become an active, safety-bearing
# fact attributed to the reconciling doctor.


class PendingReconciliationResponse(BaseModel):
    patient_id: int
    total: int
    medications: List[MedicationResponse]


class MedicationReconcileRequest(BaseModel):
    action: str = Field(..., description="'confirm' or 'reject'")
    # Optional doctor edits applied on confirm (a reconciliation is a review, so
    # the doctor may correct the AI's dose/frequency/instructions before it goes
    # active). Ignored on reject.
    dose: Optional[str] = Field(None, max_length=100)
    frequency: Optional[str] = Field(None, max_length=100)
    dose_times: Optional[List[str]] = None
    intended_indication: Optional[str] = Field(None, max_length=512)
    notes: Optional[str] = Field(None, max_length=1000)
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    course_is_ongoing: Optional[bool] = None
    # Activate even though the schedule cannot resolve. The drug then reaches
    # `known_medications` for interaction checking, but fires no reminder and
    # the patient cannot log it until the times are configured.
    activate_without_schedule: bool = False


@router.get("/{patient_id}/pending-reconciliation", response_model=PendingReconciliationResponse)
def list_pending_reconciliation(
    patient_id: int,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """List AI-proposed medications awaiting doctor reconciliation for a patient.

    These are inactive by design — they do not fire reminders and are excluded
    from the safety `known_medications` until reconciled.
    """
    _check_patient_manage_access(db, patient_id, current_user, clinic_id)
    meds = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.patient_id == patient_id,
            PatientMedication.clinic_id == clinic_id,
            PatientMedication.reconciliation_status == "pending",
        )
        .order_by(PatientMedication.created_at.desc())
        .all()
    )
    return {
        "patient_id": patient_id,
        "total": len(meds),
        "medications": [_to_response(m) for m in meds],
    }


@router.post("/{patient_id}/{med_id}/reconcile", response_model=MedicationResponse)
def reconcile_medication(
    patient_id: int,
    med_id: int,
    data: MedicationReconcileRequest,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Doctor reconciles a pending AI-proposed medication into (or out of) the
    patient's active record. Confirming makes it an active, safety-bearing fact
    attributed to the reconciling doctor; rejecting discards it."""
    _check_patient_manage_access(db, patient_id, current_user, clinic_id)
    action = (data.action or "").strip().lower()
    if action not in ("confirm", "reject"):
        raise HTTPException(status_code=422, detail="action must be 'confirm' or 'reject'")

    med = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.id == med_id,
            PatientMedication.patient_id == patient_id,
            PatientMedication.clinic_id == clinic_id,
        )
        .first()
    )
    if not med:
        raise HTTPException(status_code=404, detail="Medication not found")
    if med.reconciliation_status != "pending":
        # Idempotency / guard: only pending rows can be reconciled. Re-confirming
        # an already-reconciled row (or reconciling a doctor-entered one) is a
        # client error, not a silent no-op that could mask a workflow bug.
        raise HTTPException(
            status_code=409,
            detail=f"Medication is not pending reconciliation (status={med.reconciliation_status})",
        )

    if action == "reject":
        med.reconciliation_status = "rejected"
        med.is_active = False
        db.commit()
        db.refresh(med)
        logger.info(
            "[Meds] Rejected AI medication med_id=%s patient_id=%s by user=%s",
            med_id,
            patient_id,
            current_user.id,
        )
        return _to_response(med)

    # confirm: apply optional doctor edits, then activate + reconcile. The
    # reconciling doctor becomes the accountable author of the active row.
    if data.dose is not None:
        med.dose = data.dose
    if data.intended_indication is not None:
        med.intended_indication = data.intended_indication
    if data.notes is not None:
        med.notes = data.notes
    _configure_schedule(med, data, current_user.id)

    # The course truly STARTS now (reconciliation/activation), not when the AI
    # proposed it. Re-anchor the [start_date, end_date] window to now, preserving
    # its length, so a finite course confirmed days late still gets its full
    # remaining length (and an unbounded one simply starts today).
    activate_medication_course(med, datetime.now(timezone.utc))
    _assert_schedulable(
        [med],
        acknowledged=data.activate_without_schedule,
        doctor_id=current_user.id,
    )

    med.reconciliation_status = "reconciled"
    med.is_active = True
    med.entered_by = current_user.id
    db.commit()
    db.refresh(med)
    logger.info(
        "[Meds] Reconciled AI medication med_id=%s patient_id=%s by user=%s",
        med_id,
        patient_id,
        current_user.id,
    )
    _notify_patient_medication_event(
        db,
        event_type="medication_added",
        patient_id=patient_id,
        drug_label=f"{med.drug_name} {med.dose or ''}".strip(),
    )
    return _to_response(med)


class BulkReconcileResponse(BaseModel):
    patient_id: int
    reconciled: int
    medications: List[MedicationResponse]


@router.post("/{patient_id}/reconcile-pending", response_model=BulkReconcileResponse)
def reconcile_pending_medications(
    patient_id: int,
    activate_without_schedule: bool = Query(
        False,
        description=(
            "Activate medications whose schedule cannot resolve. They reach "
            "interaction checking but fire no reminder until times are set."
        ),
    ),
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Confirm ALL of a patient's pending AI-proposed medications in one action,
    attributed to the requesting doctor.

    This is the reconciliation step of the doctor's "approve & send" flow: the
    plan's medications were already shown drug-by-drug (with editable dose times)
    in the plan composer, so the doctor's approval IS the per-drug review the
    reconciliation gate requires. Confirming here flips each pending row to an
    active, reminder-firing, safety-bearing fact (`is_active=True`,
    `reconciliation_status='reconciled'`) attributed to the reconciling doctor —
    exactly the per-med `/reconcile` confirm path, applied to the whole pending
    set. The doctor's edited dose_times (carried onto the pending rows at
    delivery) are preserved; nothing here re-derives or overwrites them.

    Idempotent: a second call finds no pending rows and reconciles zero. Only
    rows already persisted as pending are touched — a drug the doctor removed in
    the composer never becomes a pending row, so it is never activated here.
    """
    _check_patient_manage_access(db, patient_id, current_user, clinic_id)

    pending = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.patient_id == patient_id,
            PatientMedication.clinic_id == clinic_id,
            PatientMedication.reconciliation_status == "pending",
        )
        .all()
    )

    now = datetime.now(timezone.utc)
    for med in pending:
        activate_medication_course(med, now)
    # Whole-batch gate: this endpoint takes no per-drug payload, so a doctor
    # cannot supply missing clocks here. Failing names them, and the composer's
    # PATCH .../schedule is where they get set.
    _assert_schedulable(
        pending,
        acknowledged=activate_without_schedule,
        doctor_id=current_user.id,
    )

    reconciled: List[PatientMedication] = []
    for med in pending:
        med.reconciliation_status = "reconciled"
        med.is_active = True
        med.entered_by = current_user.id
        reconciled.append(med)

    if reconciled:
        db.commit()
        for med in reconciled:
            db.refresh(med)
        logger.info(
            "[Meds] Bulk-reconciled %d pending AI medications patient_id=%s by user=%s",
            len(reconciled),
            patient_id,
            current_user.id,
        )

    return {
        "patient_id": patient_id,
        "reconciled": len(reconciled),
        "medications": [_to_response(m) for m in reconciled],
    }
