# AUDIT-FIX-V4
"""
Adverse Event Reporting API - MED-05 FIX
=========================================
FDA/regulatory compliant adverse event tracking.
"""

import uuid
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict, Field

from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id
from app.core.db_thread import db_in_thread
from app.models.adverse_event import AdverseEvent
from app.models.patient import Patient
from app.models.ai_audit_log import AIAuditLog
from app.core.messages import get_message, MessageKey

router = APIRouter()


class AdverseEventCreate(BaseModel):
    event_type: str = Field(..., description="Type: fall, pain_increase, adverse_reaction, other")
    severity: str = Field(..., description="Severity: mild, moderate, severe")
    description: str = Field(..., min_length=10, max_length=2000)
    related_exercise_id: Optional[int] = None
    occurred_at: Optional[datetime] = None


class AdverseEventOut(BaseModel):
    id: int
    patient_id: Optional[int]
    event_type: str
    severity: str
    description: Optional[str] = None
    related_exercise_id: Optional[int] = None
    occurred_at: Optional[datetime] = None
    reported_at: datetime
    status: str

    model_config = ConfigDict(from_attributes=True)


def _event_to_out(ev: AdverseEvent) -> AdverseEventOut:
    """Map the DB row (exercise_id / onset_date) to the public wire schema
    (related_exercise_id / occurred_at) so the frontend contract does not
    leak the internal column names."""
    return AdverseEventOut(
        id=ev.id,
        patient_id=ev.patient_id,
        event_type=ev.event_type,
        severity=ev.severity,
        description=ev.description,
        related_exercise_id=ev.exercise_id,
        occurred_at=ev.onset_date,
        reported_at=ev.reported_at or datetime.now(timezone.utc),
        status=ev.status or "reported",
    )


def get_patient_from_token(db: Session, token_data, clinic_id: int) -> Patient:
    user_id = token_data.id
    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == user_id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))
    return patient


@router.post("/", response_model=AdverseEventOut, status_code=status.HTTP_201_CREATED)
async def report_adverse_event(
    event: AdverseEventCreate,
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Report an adverse event during rehabilitation.
    Automatically notifies assigned doctor.
    """

    def _record():
        patient = get_patient_from_token(db, token_data, clinic_id)

        # event_code is NOT NULL + unique; synthesize a stable, human-readable id.
        now = datetime.now(timezone.utc)
        _event_code = f"AE-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:10].upper()}"

        new_event = AdverseEvent(
            event_code=_event_code,
            patient_id=patient.id,
            event_type=event.event_type,
            severity=event.severity,
            description=event.description,
            exercise_id=event.related_exercise_id,  # model column name
            onset_date=event.occurred_at or now,  # model column name
            reported_by_role="patient",
            status="reported",
        )

        db.add(new_event)

        # Audit log for adverse event reporting (aligned with AIAuditLog model schema)
        audit_log = AIAuditLog(
            audit_id=str(uuid.uuid4()),
            action_type="adverse_event_reported",
            patient_id=patient.id,
            user_id=patient.user_id,
            input_summary=f"Event type: {event.event_type}, Severity: {event.severity}",
            status="completed",
            requires_review="true" if event.severity == "severe" else "false",
        )
        db.add(audit_log)

        db.commit()
        db.refresh(new_event)

        # AUDIT-FIX-V4: Use DoctorPatient relationship (patient.doctor_id is legacy/missing)
        from app.models.doctor_patient import DoctorPatient as _DP

        _dp_rel = db.query(_DP).filter(_DP.patient_id == patient.id, _DP.status == "active").first()
        _doc_user = patient_name = None
        if _dp_rel and _dp_rel.doctor_id:
            from app.models.user import User as _U

            _doc_user = db.query(_U).filter(_U.id == _dp_rel.doctor_id).first()
            # display_name lazy-loads patient.user: read it here, not on the loop.
            patient_name = patient.display_name or f"Patient #{patient.id}"
        return patient, new_event, _doc_user, patient_name

    patient, new_event, _doc_user, patient_name = await db_in_thread(_record)
    if _doc_user:
        # Route severe events through the tier-1 critical path so they
        # bypass coalesce + quiet hours; everything else stays tier 2.
        from app.services.notification_router import notify_async as _ae_notify

        _is_severe = (event.severity or "").lower() == "severe"
        await _ae_notify(
            db,
            "adverse_event_severe" if _is_severe else "adverse_event",
            doctor_user_id=_doc_user.id,
            patient_id=patient.id,
            template_key="adverse_event_doctor",
            template_params={
                "patient_name": patient_name,
                "event_type": event.event_type,
                "severity": event.severity,
            },
            severity="critical" if _is_severe else "high",
            reference_type="adverse_event",
            reference_id=new_event.id,
            dedup_ref_key=f"adverse:{new_event.id}",
        )

    return _event_to_out(new_event)


@router.get("/", response_model=List[AdverseEventOut])
def get_my_adverse_events(
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get all adverse events for current patient."""
    patient = get_patient_from_token(db, token_data, clinic_id)

    events = (
        db.query(AdverseEvent)
        .filter(AdverseEvent.patient_id == patient.id)
        .order_by(AdverseEvent.reported_at.desc())
        .all()
    )
    return [_event_to_out(e) for e in events]


@router.get("/{event_id}", response_model=AdverseEventOut)
def get_adverse_event(
    event_id: int,
    token_data=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get specific adverse event details."""
    patient = get_patient_from_token(db, token_data, clinic_id)

    event = (
        db.query(AdverseEvent)
        .filter(AdverseEvent.id == event_id, AdverseEvent.patient_id == patient.id)
        .first()
    )

    if not event:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.ADVERSE_EVENT_NOT_FOUND))

    return _event_to_out(event)
