"""
Patient Lab Results CRUD API v1.0
==================================
Create, read, and manage lab results with automatic abnormal value
notifications to the assigned doctor.

Model: PatientLabResult (already exists in DB)
Interpretation: app.domain.lab_result_assessment -- the result's own reference
range in the result's own unit; never a host table, never a critical claim.
Notifications: a result abnormal against its own range triggers a doctor alert
via NotificationRouter.

Created: 2026-03-22
"""

import logging
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import null as sa_null
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps.patient_access import assert_not_system_admin
from app.api.deps import (
    get_current_user,
    require_verified_doctor,
    get_user_id_as_int,
    get_current_clinic_id,
    require_role,
)
from app.models.patient_lab_result import PatientLabResult
from app.models.patient import Patient
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.user import User
from app.domain.lab_result_assessment import assess_lab_result

logger = logging.getLogger(__name__)
router = APIRouter()


def _get_self_patient(db: Session, user: User, clinic_id: int) -> Optional[Patient]:
    enrollment = getattr(user, "current_patient_enrollment", None)
    if enrollment is not None:
        return enrollment
    return (
        db.query(Patient)
        .filter(
            Patient.user_id == user.id,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )


def _hide_unreleased(query, user: User):
    """Drop results still held for clinician review, for patient callers only.

    Applied at every read a patient can reach — not just `/my`. Six of the
    reads in this module take `get_current_user` and lean on
    `_check_patient_access`, which answers "may this person see this patient's
    labs" and NOT "has this result been released", so gating only the obvious
    endpoint would have left `/{patient_id}` and `/{patient_id}/abnormal` as
    open doors to the same held rows.
    """
    if getattr(user, "role", None) == "patient":
        return query.filter(PatientLabResult.released_at.isnot(None))
    return query


def _check_patient_access(db: Session, patient_id: int, user: User, clinic_id: int) -> None:
    # Lab results are clinical content; system administration reads none of them.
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


# ─── Schemas ──────────────────────────────────────────────────────────


class LabResultCreate(BaseModel):
    test_name: str = Field(
        ..., min_length=1, max_length=100, description="e.g. creatinine, egfr, hba1c"
    )
    test_category: Optional[str] = Field(
        None, description="renal, metabolic, hematologic, hepatic, cardiac"
    )
    loinc_code: Optional[str] = None
    # A measurement is a finite number; NaN/inf is refused at the boundary.
    value: float = Field(..., allow_inf_nan=False)
    unit: str = Field(..., min_length=1, max_length=30)
    reference_min: Optional[float] = None
    reference_max: Optional[float] = None
    collected_at: Optional[datetime] = None
    reported_by: Optional[str] = None
    notes: Optional[str] = None


class LabResultOut(BaseModel):
    id: int
    patient_id: int
    test_name: str
    test_category: Optional[str] = None
    value: float
    unit: str
    reference_min: Optional[float] = None
    reference_max: Optional[float] = None
    # None = UNASSESSED (no usable range/unit): unknown, never "normal".
    is_abnormal: Optional[bool] = None
    abnormal_direction: Optional[str] = None
    collected_at: Optional[datetime] = None
    reported_by: Optional[str] = None
    is_current: bool
    created_at: Optional[datetime] = None
    # v1113 review-and-release. `released_at is None` means the result is held
    # for clinician review; a patient never receives such a row at all, so for
    # them this field is always populated.
    reviewed_at: Optional[datetime] = None
    released_at: Optional[datetime] = None
    release_note: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


class LabTrendOut(BaseModel):
    test_name: str
    values: List[dict]
    trend: str  # improving, stable, worsening, insufficient_data


class PatientLabsDashboardOut(BaseModel):
    labs: List[LabResultOut]
    total: int


# ─── Endpoints ────────────────────────────────────────────────────────


class LabReleaseIn(BaseModel):
    release_note: Optional[str] = Field(None, max_length=500)


@router.get("/pending-review", response_model=List[LabResultOut])
def get_labs_pending_review(
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Results held for this doctor's review, most abnormal first.

    Declared before `/{patient_id}` — that route is an int path param, so
    "pending-review" would 422 rather than 404 if the dynamic route matched
    first, which is a confusing way to lose an endpoint.

    Scoped by active assignment, so a doctor sees the queue for their own
    caseload and nobody else's.
    """
    doctor_id = get_user_id_as_int(current_user)
    patient_ids = [
        row[0]
        for row in db.query(DoctorPatient.patient_id)
        .filter(active_assignment_filter(doctor_id=doctor_id, clinic_id=clinic_id))
        .all()
    ]
    if not patient_ids:
        return []

    return (
        db.query(PatientLabResult)
        .filter(
            PatientLabResult.patient_id.in_(patient_ids),
            PatientLabResult.released_at.is_(None),
        )
        .order_by(
            # Abnormal first, then the rest; UNASSESSED (NULL) placed explicitly
            # so PostgreSQL and SQLite order the queue the same way.
            PatientLabResult.is_abnormal.desc().nulls_last(),
            PatientLabResult.created_at.desc(),
        )
        .limit(limit)
        .all()
    )


@router.post("/results/{result_id}/release", response_model=LabResultOut)
def release_lab_result(
    result_id: int,
    data: LabReleaseIn | None = None,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Review a held result and release it to the patient.

    Review and release are stamped together because this endpoint IS the
    review: there is no state in which a clinician has looked at a result and
    decided not to release it — that decision is "not yet", which is the row
    staying in `pending-review`.

    Idempotent: releasing an already-released result returns it unchanged
    rather than re-stamping, so a double tap cannot rewrite the moment a
    patient became able to see their own result.
    """
    result = db.query(PatientLabResult).filter(PatientLabResult.id == result_id).first()
    if not result:
        raise HTTPException(status_code=404, detail="Lab result not found")
    _check_patient_access(db, result.patient_id, current_user, clinic_id)

    if result.released_at is None:
        now = datetime.now(timezone.utc)
        result.reviewed_at = now
        result.reviewed_by = get_user_id_as_int(current_user)
        result.released_at = now
        if data and data.release_note:
            result.release_note = data.release_note
        db.commit()
        db.refresh(result)
    return result


@router.post("/{patient_id}", response_model=LabResultOut, status_code=201)
def create_lab_result(
    patient_id: int,
    data: LabResultCreate,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Create a new lab result for a patient.
    Automatically classifies abnormal values and notifies doctor for critical results.
    """
    doctor_id = get_user_id_as_int(current_user)

    # Verify doctor owns patient
    rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_id, patient_id=patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    if not rel:
        raise HTTPException(status_code=404, detail="Patient not found or not assigned to you")

    # Mark previous results for same test as not current
    db.query(PatientLabResult).filter(
        PatientLabResult.patient_id == patient_id,
        PatientLabResult.test_name == data.test_name,
        PatientLabResult.is_current == True,
    ).update({"is_current": False})

    # The result's own range, in the result's own unit; UNASSESSED otherwise.
    assessment = assess_lab_result(data.value, data.unit, data.reference_min, data.reference_max)

    lab = PatientLabResult(
        patient_id=patient_id,
        test_name=data.test_name,
        test_category=data.test_category,
        loinc_code=data.loinc_code,
        value=data.value,
        unit=data.unit,
        reference_min=data.reference_min,
        reference_max=data.reference_max,
        # UNASSESSED is written as SQL NULL explicitly: the model's Python
        # default (False) would otherwise turn "unknown" into "normal".
        is_abnormal=assessment.is_abnormal if assessment.assessed else sa_null(),
        abnormal_direction=assessment.direction,
        collected_at=data.collected_at or datetime.now(timezone.utc),
        reported_by=data.reported_by,
        notes=data.notes,
        is_current=True,
        # v1113: a NORMAL result goes straight to the patient — holding it
        # would add a review step with nothing to review. An ABNORMAL one is
        # held, because the alternative is a patient reading "HIGH potassium"
        # on their phone before any clinician has spoken to them. An
        # UNASSESSED one is held too: nobody has judged it yet.
        # Same instant either way once released; what the gate buys is the
        # ORDER of "someone told me" and "I read it".
        released_at=datetime.now(timezone.utc) if assessment.is_abnormal is False else None,
    )
    db.add(lab)
    db.commit()
    db.refresh(lab)

    # ─── Notify doctor for a result abnormal against its own range ───
    # The patient's name is NOT read here: notices are stored by patient id
    # and the name is resolved at render time (notification_identity, W6-3).
    # Reading `patient.first_name` -- an attribute Patient does not have --
    # raised AttributeError inside the old try-block, so no lab alert was
    # ever sent.
    if assessment.is_abnormal:
        try:
            from app.services.notification_router import notify

            notify(
                db,
                "patient_alert",
                patient_id=patient_id,
                template_key="patient_alert",
                template_params={
                    "patient_id": patient_id,
                    "kind": "lab",
                    "detail": f"{data.test_name} = {data.value} {data.unit} ({assessment.direction})",
                },
                severity="normal",
            )
        except Exception:
            # The result is stored either way; a dropped clinician alert must
            # leave a trace with its stack, not a one-line warning.
            logger.exception("[LabNotif] lab alert dispatch failed")

    return lab


# ═══════════════════════════════════════════════════════════════════════
# PATIENT ENDPOINTS
# ═══════════════════════════════════════════════════════════════════════


@router.get("/my", response_model=List[LabResultOut])
def get_my_labs(
    current_only: bool = True,
    test_name: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient views their own lab results."""
    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == current_user.id,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )
    if not patient:
        return []

    query = _hide_unreleased(
        db.query(PatientLabResult).filter(PatientLabResult.patient_id == patient.id),
        current_user,
    )

    if current_only:
        query = query.filter(PatientLabResult.is_current == True)
    if test_name:
        query = query.filter(PatientLabResult.test_name == test_name)

    labs = query.order_by(PatientLabResult.created_at.desc()).limit(limit).all()
    return labs


@router.get("/", response_model=PatientLabsDashboardOut)
def get_my_labs_dashboard(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_only: bool = False,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Frontend-compatible patient labs dashboard payload."""
    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == current_user.id,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )
    if not patient:
        return {"labs": [], "total": 0}

    query = _hide_unreleased(
        db.query(PatientLabResult).filter(PatientLabResult.patient_id == patient.id), current_user
    )
    if current_only:
        query = query.filter(PatientLabResult.is_current == True)

    total = query.count()
    labs = query.order_by(PatientLabResult.created_at.desc()).offset(offset).limit(limit).all()
    return {"labs": labs, "total": total}


@router.get("/{patient_id}", response_model=List[LabResultOut])
def get_patient_labs(
    patient_id: int,
    current_only: bool = True,
    test_name: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get lab results for a patient."""
    _check_patient_access(db, patient_id, current_user, clinic_id)
    query = _hide_unreleased(
        db.query(PatientLabResult).filter(PatientLabResult.patient_id == patient_id), current_user
    )

    if current_only:
        query = query.filter(PatientLabResult.is_current == True)
    if test_name:
        query = query.filter(PatientLabResult.test_name == test_name)

    labs = query.order_by(PatientLabResult.created_at.desc()).limit(limit).all()
    return labs


@router.get("/{patient_id}/latest", response_model=List[LabResultOut])
def get_latest_labs(
    patient_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get the most recent result for each test type."""
    _check_patient_access(db, patient_id, current_user, clinic_id)
    labs = (
        _hide_unreleased(db.query(PatientLabResult), current_user)
        .filter(
            PatientLabResult.patient_id == patient_id,
            PatientLabResult.is_current == True,
        )
        .order_by(PatientLabResult.test_name)
        .all()
    )
    return labs


@router.get("/{patient_id}/trend/{test_name}", response_model=LabTrendOut)
def get_lab_trend(
    patient_id: int,
    test_name: str,
    days: int = Query(90, ge=7, le=365),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get trend for a specific lab test over time."""
    _check_patient_access(db, patient_id, current_user, clinic_id)
    from datetime import timedelta

    since = datetime.now(timezone.utc) - timedelta(days=days)

    labs = (
        _hide_unreleased(db.query(PatientLabResult), current_user)
        .filter(
            PatientLabResult.patient_id == patient_id,
            PatientLabResult.test_name == test_name,
            PatientLabResult.created_at >= since,
        )
        .order_by(PatientLabResult.created_at.asc())
        .all()
    )

    values = [
        {
            "value": float(lab.value),
            "unit": lab.unit,
            "date": lab.collected_at.isoformat()
            if lab.collected_at
            else lab.created_at.isoformat()
            if lab.created_at
            else None,
            "is_abnormal": lab.is_abnormal,
        }
        for lab in labs
    ]

    # Compute trend -- only across values reported in ONE unit. 1.0 mg/dL
    # followed by 88 umol/L is the same creatinine, not an increase.
    trend = "insufficient_data"
    units = {(lab.unit or "").strip() for lab in labs}
    if len(values) >= 3 and len(units) == 1 and "" not in units:
        first_half = [v["value"] for v in values[: len(values) // 2]]
        second_half = [v["value"] for v in values[len(values) // 2 :]]
        avg_first = sum(first_half) / len(first_half)
        avg_second = sum(second_half) / len(second_half)
        diff = avg_second - avg_first
        if abs(diff) < avg_first * 0.05:
            trend = "stable"
        elif diff > 0:
            trend = "increasing"
        else:
            trend = "decreasing"

    return LabTrendOut(test_name=test_name, values=values, trend=trend)


@router.get("/{patient_id}/abnormal", response_model=List[LabResultOut])
def get_abnormal_labs(
    patient_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get all current abnormal lab results for a patient."""
    _check_patient_access(db, patient_id, current_user, clinic_id)
    labs = (
        _hide_unreleased(db.query(PatientLabResult), current_user)
        .filter(
            PatientLabResult.patient_id == patient_id,
            PatientLabResult.is_current == True,
            PatientLabResult.is_abnormal == True,
        )
        .order_by(PatientLabResult.abnormal_direction.desc())
        .all()
    )
    return labs
