"""Patient 360 API: the clinician's record statements, field history, timeline and series.

Mounted inside the plan-generation router (host prefix ``/api/plans``), so no host file
changes: ``/api/plans/patient360/...``. Every route requires a verified doctor with an
active assignment to the patient in the resolved clinic (``assert_patient_access``); every
write and every history read leaves an ``audit_logs`` row (identifiers only, no PHI).
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.api.deps.patient_access import assert_patient_access
from app.db.database import get_db
from app.features.patient360.application.clinical_entries import (
    EntryRefused,
    authors,
    field_history,
    record_entry,
)
from app.features.patient360.application.current_plan_view import build_plan_view
from app.features.patient360.application.timeline import build_series, build_timeline
from app.models.audit_log import AuditLog
from app.models.patient import Patient
from app.schemas import chart_vocabulary as vocab

router = APIRouter(prefix="/patient360", tags=["Patient 360"])


class RecordStatement(BaseModel):
    state: Literal["present", "not_recorded", "not_assessed", "pending_verification", "not_applicable", "unavailable"]
    value: Optional[Any] = None
    reason: Optional[str] = Field(default=None, max_length=2000)
    source: Literal["clinician", "patient_reported"] = "clinician"
    # Optimistic concurrency: the version the editor saw (None for a first statement).
    expected_version: Optional[int] = None


class EntryOut(BaseModel):
    entry_id: int
    field: str
    state: str
    value: Optional[Any] = None
    reason: Optional[str] = None
    source: str
    version: int
    is_current: bool
    recorded_at: Optional[datetime] = None
    recorded_by_name: Optional[str] = None


def _patient(db: Session, user, patient_id: int, clinic_id: int) -> Patient:
    if getattr(user, "role", None) != "doctor":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the assigned doctor may use the chart record")
    assert_patient_access(db, user, patient_id, clinic_id)
    patient = db.query(Patient).filter(Patient.id == patient_id, Patient.clinic_id == clinic_id).first()
    if patient is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found")
    return patient


def _audit(db: Session, user, *, event: str, action: str, patient_id: int, detail: dict) -> None:
    db.add(AuditLog(event_type=event, actor_id=user.id, actor_role="doctor", resource_type="patient",
                    resource_id=str(patient_id), action=action,
                    detail=json.dumps(detail, sort_keys=True, separators=(",", ":")), success="true"))


def _out(rows, names) -> list[EntryOut]:
    return [
        EntryOut(entry_id=r.id, field=r.field, state=r.state, value=r.value, reason=r.reason, source=r.source,
                 version=r.version, is_current=bool(r.is_current), recorded_at=r.recorded_at,
                 recorded_by_name=(names.get(r.recorded_by).name if names.get(r.recorded_by) else None))
        for r in rows
    ]


@router.get("/vocabulary")
def get_vocabulary(current_user=Depends(require_verified_doctor())):
    return vocab.vocabulary_payload()


@router.put("/{patient_id}/record/{field}", response_model=EntryOut)
def put_record_statement(
    patient_id: int,
    field: str,
    body: RecordStatement,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    patient = _patient(db, current_user, patient_id, clinic_id)
    from app.services.patient_chart_service import field_has_record

    try:
        entry = record_entry(db, patient=patient, clinic_id=clinic_id, field=field, state=body.state, value=body.value,
                             reason=body.reason, source=body.source, recorded_by=current_user,
                             expected_version=body.expected_version,
                             has_record=field_has_record(db, patient, clinic_id, field))
        _audit(db, current_user, event="patient360.record.write", action="record_statement", patient_id=patient.id,
               detail={"field": field, "state": body.state, "version": entry.version, "entry_id": entry.id, "source": body.source})
        db.commit()
    except EntryRefused as exc:
        db.rollback()
        if exc.code == "stale_version":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "stale_version", **exc.details})
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": exc.code, "message": str(exc)})
    except IntegrityError:
        # Two first statements on one field at once: the unique version refused the second.
        db.rollback()
        current = next(iter(field_history(db, patient.id, clinic_id, field)), None)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"code": "stale_version", "current_version": current.version if current is not None else None})
    db.refresh(entry)
    return _out([entry], authors(db, [entry]))[0]


@router.get("/{patient_id}/record/{field}/history", response_model=list[EntryOut])
def get_record_history(
    patient_id: int,
    field: str,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    patient = _patient(db, current_user, patient_id, clinic_id)
    if not vocab.is_field(field):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "unknown_field"})
    rows = field_history(db, patient.id, clinic_id, field)
    _audit(db, current_user, event="phi.read.patient360_record_history", action="read", patient_id=patient.id,
           detail={"field": field, "versions": len(rows)})
    db.commit()
    return _out(rows, authors(db, rows))


@router.get("/{patient_id}/timeline")
def get_timeline(
    patient_id: int,
    before: Optional[str] = Query(None, max_length=120),
    limit: int = Query(50, ge=1, le=200),
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    patient = _patient(db, current_user, patient_id, clinic_id)
    page = build_timeline(db, patient.id, clinic_id, before=before, limit=limit, doctor_id=current_user.id)
    _audit(db, current_user, event="phi.read.patient360_timeline", action="read", patient_id=patient.id,
           detail={"events": len(page["events"])})
    db.commit()
    return page


@router.get("/{patient_id}/series")
def get_series(
    patient_id: int,
    days: int = Query(90, ge=1, le=730),
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    patient = _patient(db, current_user, patient_id, clinic_id)
    series = build_series(db, patient.id, clinic_id, days=days)
    _audit(db, current_user, event="phi.read.patient360_series", action="read", patient_id=patient.id, detail={"days": days})
    db.commit()
    return series


@router.get("/{patient_id}/plan")
def get_current_plan(
    patient_id: int,
    lang: str = Query("en", pattern="^(en|ru|uz|uz-Cyrl|uz-cyrl)$"),
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """The approved, current, executable plan as persisted (never a draft)."""
    patient = _patient(db, current_user, patient_id, clinic_id)
    view = build_plan_view(db, patient.id, clinic_id, lang=lang)
    _audit(db, current_user, event="phi.read.patient360_plan", action="read", patient_id=patient.id,
           detail={"plan_id": (view.get("plan") or {}).get("plan_id")})
    db.commit()
    return view
