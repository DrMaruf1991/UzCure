import logging

logger = logging.getLogger(__name__)
"""
Teleconsultation API Endpoints
==============================
Video consultation scheduling and management.
Created: v0.7.2
"""

from datetime import datetime, timedelta, timezone
from typing import Optional, List, Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id
from app.models.teleconsultation import TeleconsultSession, TeleconsultAvailability
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.user import User
from app.services.zoom_video_sdk import generate_video_sdk_token
from app.core.messages import get_message, MessageKey

from app.schemas.responses import (
    TeleconsultActionResponse,
    DoctorAvailabilityResponse,
    StatusResponse,
)


router = APIRouter()

# Patient should see newly requested bookings in upcoming list too.
UPCOMING_VISIBLE_STATUSES = ("pending", "scheduled", "in_progress")
TELECONSULT_ALLOWED_STATUSES = (
    "pending",
    "scheduled",
    "in_progress",
    "completed",
    "cancelled",
    "no_show",
)
MAX_PENDING_BOOKINGS_PER_PATIENT = 2
MAX_PENDING_BOOKINGS_PER_DOCTOR = 2
MAX_DOCTOR_MEETINGS_PER_PATIENT = 5
DOCTOR_ACTIVE_MEETING_STATUSES = ("pending", "scheduled", "in_progress")
EARLY_JOIN_BUFFER_MINUTES = 5


class TeleconsultSessionCreate(BaseModel):
    patient_id: int
    scheduled_at: datetime
    duration_minutes: int = 30
    title: Optional[str] = None


class TeleconsultSessionResponse(BaseModel):
    id: int
    doctor_id: int
    doctor_name: Optional[str] = None
    patient_id: int
    session_code: str
    title: Optional[str]
    scheduled_at: datetime
    duration_minutes: int
    status: str
    doctor_notes: Optional[str]
    patient_rating: Optional[int]

    model_config = ConfigDict(from_attributes=True)


class PatientSessionUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    scheduled_at: Optional[datetime] = None
    duration_minutes: Optional[int] = Field(default=None, ge=15, le=120)

    @field_validator("scheduled_at")
    @classmethod
    def validate_future(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return value
        if value.tzinfo is None:
            raise ValueError("scheduled_at must include timezone")
        if value <= datetime.now(timezone.utc):
            raise ValueError("scheduled_at must be in the future")
        return value


class TeleconsultSessionUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    scheduled_at: Optional[datetime] = None
    status: Optional[
        Literal["pending", "scheduled", "in_progress", "completed", "cancelled", "no_show"]
    ] = None
    doctor_notes: Optional[str] = Field(default=None, max_length=5000)
    patient_feedback: Optional[str] = Field(default=None, max_length=2000)
    patient_rating: Optional[int] = Field(default=None, ge=1, le=5)

    @field_validator("scheduled_at")
    @classmethod
    def validate_update_scheduled_at(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return value
        if value.tzinfo is None:
            raise ValueError("scheduled_at must include timezone")
        if value <= datetime.now(timezone.utc):
            raise ValueError("scheduled_at must be in the future")
        return value

    @field_validator("title")
    @classmethod
    def normalize_update_title(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class TeleconsultBookRequest(BaseModel):
    doctor_id: int = Field(..., gt=0)
    scheduled_at: datetime
    duration_minutes: int = Field(default=30, ge=5, le=180)
    title: Optional[str] = Field(default=None, max_length=200)

    @field_validator("scheduled_at")
    @classmethod
    def validate_scheduled_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("scheduled_at must include timezone")
        if value <= datetime.now(timezone.utc):
            raise ValueError("scheduled_at must be in the future")
        return value

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class TeleconsultDecisionRequest(BaseModel):
    decision: Literal["accept", "reject"]
    reason: Optional[str] = None


class SessionTokenResponse(BaseModel):
    token: str
    session_name: str


class VideoSdkPayload(BaseModel):
    token: str
    session_name: str


class VideoPermissionPayload(BaseModel):
    can_use_microphone: bool
    can_use_camera: bool
    can_share_screen: bool
    can_record: bool


def _build_teleconsult_zoom_permissions(
    *, is_host: bool, recording_consent: bool
) -> dict[str, bool]:
    """Return frontend-facing media permissions for Zoom session controls."""
    return {
        "can_use_microphone": True,
        "can_use_camera": True,
        "can_share_screen": is_host,
        "can_record": is_host and recording_consent,
    }


def _assert_session_window_open(
    session: TeleconsultSession, now: Optional[datetime] = None
) -> None:
    """Allow actions within [scheduled_at - buffer, scheduled_at + duration_minutes]."""
    current_time = now or datetime.now(timezone.utc)
    scheduled_at = session.scheduled_at
    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)

    duration_minutes = int(session.duration_minutes or 30)
    window_start = scheduled_at - timedelta(minutes=EARLY_JOIN_BUFFER_MINUTES)
    window_end = scheduled_at + timedelta(minutes=duration_minutes)

    if current_time < window_start:
        raise HTTPException(status_code=409, detail="Session has not started yet")
    if current_time > window_end:
        raise HTTPException(status_code=409, detail="Session window has ended")


def _assert_no_doctor_time_conflict(
    db: Session,
    *,
    doctor_id: int,
    scheduled_at: datetime,
    duration_minutes: int,
    exclude_session_id: Optional[int] = None,
) -> None:
    """Reject the call if doctor already has an active meeting overlapping
    the candidate window [scheduled_at, scheduled_at + duration).

    Overlap rule: existing.start < candidate.end AND existing.end > candidate.start.
    Looks across all patients (the old check only counted per-patient pairs,
    so the same doctor could double-book two patients at the same time).
    """
    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
    candidate_end = scheduled_at + timedelta(minutes=int(duration_minutes or 30))

    query = db.query(TeleconsultSession).filter(
        TeleconsultSession.doctor_id == int(doctor_id),
        TeleconsultSession.status.in_(DOCTOR_ACTIVE_MEETING_STATUSES),
        TeleconsultSession.scheduled_at < candidate_end,
    )
    if exclude_session_id is not None:
        query = query.filter(TeleconsultSession.id != int(exclude_session_id))

    for existing in query.all():
        existing_start = existing.scheduled_at
        if existing_start.tzinfo is None:
            existing_start = existing_start.replace(tzinfo=timezone.utc)
        existing_end = existing_start + timedelta(minutes=int(existing.duration_minutes or 30))
        if existing_end > scheduled_at:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Doctor already has a meeting overlapping this slot "
                    f"(session {existing.id} from {existing_start.isoformat()})."
                ),
            )


def _assert_completed_update_is_status_only(
    *, current_status: Optional[str], data: TeleconsultSessionUpdate
) -> None:
    """Allow completed transition only via a status-only update payload."""
    if data.status != "completed":
        return
    if (current_status or "scheduled").lower() == "completed":
        return

    extra_fields = {field_name for field_name in data.model_fields_set if field_name != "status"}
    if extra_fields:
        raise HTTPException(
            status_code=409,
            detail="When completing a session, only 'status' may be updated in the same request",
        )


def _auto_cancel_elapsed_scheduled_sessions(
    db: Session,
    sessions: list[TeleconsultSession],
    *,
    now: Optional[datetime] = None,
) -> int:
    """Auto-transition stale sessions whose window has elapsed.

    Distinct semantics per starting status (was previously a single
    "cancelled" outcome, which mislabeled meetings that actually happened):

      pending     -> cancelled  (request lapsed, doctor never decided)
      scheduled   -> cancelled  (no one ever joined the slot)
      in_progress -> completed  (meeting started and ran past its window;
                                 doctor forgot to mark it complete)

    Returns the number of rows mutated regardless of which transition fired.
    """
    current_time = now or datetime.now(timezone.utc)
    mutated = 0
    auto_cancelled: list[TeleconsultSession] = []
    for session in sessions:
        status = (session.status or "").lower()
        if status not in ("scheduled", "pending", "in_progress"):
            continue
        scheduled_at = session.scheduled_at
        if scheduled_at.tzinfo is None:
            scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
        duration_minutes = int(session.duration_minutes or 30)
        threshold = (
            scheduled_at
            if status == "pending"
            else scheduled_at + timedelta(minutes=duration_minutes)
        )
        if current_time <= threshold:
            continue

        if status == "in_progress":
            session.status = "completed"
            window_end = scheduled_at + timedelta(minutes=duration_minutes)
            if session.ended_at is None:
                session.ended_at = window_end
            if session.actual_duration_minutes is None and session.started_at is not None:
                started_at = session.started_at
                if started_at.tzinfo is None:
                    started_at = started_at.replace(tzinfo=timezone.utc)
                session.actual_duration_minutes = max(
                    int((window_end - started_at).total_seconds() / 60), 0
                )
        else:
            session.status = "cancelled"
            auto_cancelled.append(session)
        mutated += 1

    if mutated:
        db.commit()

    # Patient-facing notice for auto-cancelled sessions (a lapsed request or a
    # no-show slot). Best-effort — must never break the read path that
    # triggered the lazy cleanup.
    for session in auto_cancelled:
        try:
            from app.services.notification_router import notify

            notify(
                db,
                "teleconsult_booking_response",
                patient_id=session.patient_id,
                template_key="teleconsult_cancelled",
                template_params={
                    "appointment_time": session.scheduled_at.isoformat()
                    if session.scheduled_at
                    else "",
                },
                reference_type="teleconsult_session",
                reference_id=session.id,
            )
        except Exception:
            # A dropped clinician notification must leave a trace. The request still succeeds -- failing the user's action because a notification could not be sent would be worse -- but the failure is no longer invisible.
            logger.exception("notification dispatch failed")

    return mutated


class TeleconsultVideoSdkResponse(BaseModel):
    status: str
    session_id: int
    message: Optional[str] = None
    video_sdk: VideoSdkPayload
    permissions: VideoPermissionPayload


class RecordingUpdate(BaseModel):
    is_recorded: bool
    recording_url: Optional[str] = None


@router.get("/my/sessions", response_model=List[TeleconsultSessionResponse])
def get_my_teleconsult_sessions(
    status: Optional[str] = Query(None, description="Filter by status"),
    limit: int = Query(20, ge=1, le=100, description="Page size"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_ACCESS)
        )

    patient = (
        db.query(Patient)
        .filter(Patient.user_id == int(user_id), Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    query = db.query(TeleconsultSession).filter(
        TeleconsultSession.patient_id == patient.id,
        TeleconsultSession.clinic_id == clinic_id,
    )

    if status:
        if status not in TELECONSULT_ALLOWED_STATUSES:
            raise HTTPException(status_code=422, detail="Invalid status filter")
        query = query.filter(TeleconsultSession.status == status)

    sessions = (
        query.order_by(TeleconsultSession.scheduled_at.desc()).offset(offset).limit(limit).all()
    )
    now = datetime.now(timezone.utc)
    _auto_cancel_elapsed_scheduled_sessions(db, sessions, now=now)

    doctor_ids = {s.doctor_id for s in sessions}
    doctors = db.query(User).filter(User.id.in_(doctor_ids)).all() if doctor_ids else []
    doctor_name_by_id = {d.id: d.full_name for d in doctors}

    return [
        {
            "id": s.id,
            "doctor_id": s.doctor_id,
            "doctor_name": doctor_name_by_id.get(s.doctor_id),
            "patient_id": s.patient_id,
            "session_code": s.session_code,
            "title": s.title,
            "scheduled_at": s.scheduled_at,
            "duration_minutes": s.duration_minutes,
            "status": s.status,
            "doctor_notes": s.doctor_notes,
            "patient_rating": s.patient_rating,
        }
        for s in sessions
    ]


@router.post("/book", response_model=TeleconsultActionResponse)
def book_teleconsult_session(
    data: TeleconsultBookRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient requests a teleconsult session with assigned doctor."""
    if current_user.role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_ACCESS)
        )

    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == int(current_user.id),
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    assignment = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=data.doctor_id, patient_id=patient.id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=403, detail="Doctor is not assigned to this patient")

    doctor = db.query(User).filter(User.id == data.doctor_id, User.role == "doctor").first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")

    patient_pending_count = (
        db.query(TeleconsultSession)
        .filter(
            TeleconsultSession.patient_id == patient.id,
            TeleconsultSession.doctor_id == data.doctor_id,
            TeleconsultSession.status == "pending",
        )
        .count()
    )
    if patient_pending_count >= MAX_PENDING_BOOKINGS_PER_PATIENT:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Maximum {MAX_PENDING_BOOKINGS_PER_PATIENT} pending requests allowed "
                f"for this doctor"
            ),
        )

    _assert_no_doctor_time_conflict(
        db,
        doctor_id=data.doctor_id,
        scheduled_at=data.scheduled_at,
        duration_minutes=data.duration_minutes,
    )

    session = TeleconsultSession(
        doctor_id=data.doctor_id,
        patient_id=patient.id,
        clinic_id=clinic_id,
        session_code=TeleconsultSession.generate_session_code(),
        title=data.title,
        scheduled_at=data.scheduled_at,
        duration_minutes=data.duration_minutes,
        status="pending",
        platform="zoom",
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    try:
        from app.services.notification_router import notify

        # Patient display name for doctor-facing card
        try:
            from app.models.user import User as _U

            _u = db.query(_U).filter(_U.id == patient.user_id).first()
            patient_name = getattr(_u, "full_name", None) or f"#{patient.id}"
        except Exception:
            patient_name = f"#{patient.id}"
        notify(
            db,
            "teleconsult_change",
            patient_id=patient.id,
            doctor_user_id=data.doctor_id,
            template_key="teleconsult_change",
            template_params={
                "patient_name": patient_name,
                "action": "booked",
                "appointment_time": session.scheduled_at.isoformat(),
            },
            severity="normal",
            reference_type="teleconsult_session",
            reference_id=session.id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request still succeeds -- failing the user's action because a notification could not be sent would be worse -- but the failure is no longer invisible.
        logger.exception("notification dispatch failed")

    return {
        "status": "pending",
        "session_id": session.id,
        "message": "Booking request sent to doctor",
    }


@router.post("/my/sessions/{session_id}/feedback", response_model=TeleconsultActionResponse)
def submit_session_feedback(
    session_id: int,
    rating: int = Query(..., ge=1, le=5),
    feedback: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_SUBMIT_FEEDBACK)
        )

    patient = (
        db.query(Patient)
        .filter(Patient.user_id == int(user_id), Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    session = (
        db.query(TeleconsultSession)
        .filter(TeleconsultSession.id == session_id, TeleconsultSession.patient_id == patient.id)
        .first()
    )

    if not session:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.SESSION_NOT_FOUND))

    if session.status != "completed":
        raise HTTPException(status_code=400, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_RATE))

    session.patient_rating = rating
    session.patient_feedback = feedback
    db.commit()

    return {"status": "success", "session_id": session.id, "message": "Feedback submitted"}


@router.get("/doctor/sessions", response_model=list[dict])  # FC-07 FIX
def get_doctor_teleconsult_sessions(
    status: Optional[str] = None,
    patient_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = current_user.id
    role = current_user.role

    if role != "doctor":
        raise HTTPException(status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_ACCESS))

    query = db.query(TeleconsultSession).filter(
        TeleconsultSession.doctor_id == int(user_id),
        TeleconsultSession.clinic_id == clinic_id,
    )

    if status:
        query = query.filter(TeleconsultSession.status == status)
    if patient_id:
        query = query.filter(TeleconsultSession.patient_id == patient_id)

    sessions = query.order_by(TeleconsultSession.scheduled_at.desc()).all()
    _auto_cancel_elapsed_scheduled_sessions(db, sessions)

    return [
        {
            "id": s.id,
            "patient_id": s.patient_id,
            "session_code": s.session_code,
            "title": s.title,
            "scheduled_at": s.scheduled_at.isoformat(),
            "duration_minutes": s.duration_minutes,
            "status": s.status,
            "doctor_notes": s.doctor_notes,
            "patient_rating": s.patient_rating,
        }
        for s in sessions
    ]


@router.post("/doctor/sessions", response_model=TeleconsultActionResponse)
def create_teleconsult_session(
    data: TeleconsultSessionCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = current_user.id
    role = current_user.role

    if role != "doctor":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_CREATE_SESSIONS)
        )

    target_patient = (
        db.query(Patient)
        .filter(Patient.id == data.patient_id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not target_patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    doctor_patient_active_meetings = (
        db.query(TeleconsultSession)
        .filter(
            TeleconsultSession.doctor_id == int(user_id),
            TeleconsultSession.patient_id == data.patient_id,
            TeleconsultSession.status.in_(DOCTOR_ACTIVE_MEETING_STATUSES),
        )
        .count()
    )
    if doctor_patient_active_meetings >= MAX_DOCTOR_MEETINGS_PER_PATIENT:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Doctor can have maximum {MAX_DOCTOR_MEETINGS_PER_PATIENT} active "
                f"meetings for this patient"
            ),
        )

    _assert_no_doctor_time_conflict(
        db,
        doctor_id=int(user_id),
        scheduled_at=data.scheduled_at,
        duration_minutes=data.duration_minutes,
    )

    session_code = TeleconsultSession.generate_session_code()

    session = TeleconsultSession(
        doctor_id=int(user_id),
        patient_id=data.patient_id,
        clinic_id=clinic_id,
        session_code=session_code,
        title=data.title,
        scheduled_at=data.scheduled_at,
        duration_minutes=data.duration_minutes,
        status="scheduled",
        platform="zoom",
    )

    db.add(session)
    db.commit()
    db.refresh(session)

    try:
        from app.services.notification_router import notify

        notify(
            db,
            "teleconsult_booking_response",
            patient_id=data.patient_id,
            template_key="teleconsult_scheduled",
            template_params={
                "doctor_name": getattr(current_user, "full_name", None) or "Doctor",
                "appointment_time": session.scheduled_at.isoformat()
                if session.scheduled_at
                else "",
            },
            reference_type="teleconsult_session",
            reference_id=session.id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request still succeeds -- failing the user's action because a notification could not be sent would be worse -- but the failure is no longer invisible.
        logger.exception("notification dispatch failed")

    return {
        "status": "scheduled",
        "session_id": session.id,
        "message": "Session created",
    }


@router.patch("/doctor/sessions/{session_id}", response_model=TeleconsultActionResponse)
def update_teleconsult_session(
    session_id: int,
    data: TeleconsultSessionUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = current_user.id
    role = current_user.role

    if role != "doctor":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_UPDATE_SESSIONS)
        )

    session = (
        db.query(TeleconsultSession)
        .join(Patient, Patient.id == TeleconsultSession.patient_id)
        .filter(
            TeleconsultSession.id == session_id,
            TeleconsultSession.doctor_id == int(user_id),
            TeleconsultSession.clinic_id == clinic_id,
        )
        .first()
    )

    if not session:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.SESSION_NOT_FOUND))

    _assert_completed_update_is_status_only(current_status=session.status, data=data)

    update_data = data.model_dump(exclude_unset=True)
    if "scheduled_at" in update_data:
        _assert_no_doctor_time_conflict(
            db,
            doctor_id=int(user_id),
            scheduled_at=update_data["scheduled_at"],
            duration_minutes=session.duration_minutes or 30,
            exclude_session_id=session.id,
        )

    for key, value in update_data.items():
        setattr(session, key, value)

    db.commit()
    db.refresh(session)

    # Notify the patient only on the changes they care about: a cancellation
    # or a time change. Notes-only / status-only-completed edits stay silent.
    try:
        from app.services.notification_router import notify

        _tmpl = None
        if update_data.get("status") == "cancelled":
            _tmpl = "teleconsult_cancelled"
        elif "scheduled_at" in update_data:
            _tmpl = "teleconsult_rescheduled"
        if _tmpl:
            notify(
                db,
                "teleconsult_booking_response",
                patient_id=session.patient_id,
                template_key=_tmpl,
                template_params={
                    "appointment_time": session.scheduled_at.isoformat()
                    if session.scheduled_at
                    else "",
                },
                reference_type="teleconsult_session",
                reference_id=session.id,
            )
    except Exception:
        # A dropped clinician notification must leave a trace. The request still succeeds -- failing the user's action because a notification could not be sent would be worse -- but the failure is no longer invisible.
        logger.exception("notification dispatch failed")

    return {"status": "updated", "session_id": session.id, "message": "Session updated"}


@router.post("/doctor/sessions/{session_id}/decision", response_model=TeleconsultActionResponse)
def decide_teleconsult_booking(
    session_id: int,
    data: TeleconsultDecisionRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Doctor accepts or rejects patient teleconsult booking request."""
    if current_user.role != "doctor":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_UPDATE_SESSIONS)
        )

    # SELECT FOR UPDATE locks the row so two concurrent decision POSTs cannot
    # both observe 'pending' and double-mutate the status (TOCTOU race).
    session = (
        db.query(TeleconsultSession)
        .join(Patient, Patient.id == TeleconsultSession.patient_id)
        .filter(
            TeleconsultSession.id == session_id,
            TeleconsultSession.doctor_id == int(current_user.id),
            TeleconsultSession.clinic_id == clinic_id,
        )
        .with_for_update(of=TeleconsultSession)
        .first()
    )
    if not session:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.SESSION_NOT_FOUND))
    if session.status not in ("pending", "scheduled"):
        raise HTTPException(
            status_code=400, detail=f"Session decision not allowed in '{session.status}' status"
        )

    accepted = data.decision == "accept"
    if accepted:
        _assert_no_doctor_time_conflict(
            db,
            doctor_id=int(current_user.id),
            scheduled_at=session.scheduled_at,
            duration_minutes=session.duration_minutes or 30,
            exclude_session_id=session.id,
        )
    session.status = "scheduled" if accepted else "cancelled"
    if data.reason:
        session.doctor_notes = data.reason
    db.commit()

    try:
        from app.services.notification_router import notify

        tmpl_key = "teleconsult_booking_accepted" if accepted else "teleconsult_booking_declined"
        notify(
            db,
            "teleconsult_booking_response",
            patient_id=session.patient_id,
            template_key=tmpl_key,
            template_params={
                "appointment_time": session.scheduled_at.isoformat(),
            },
            severity="normal",
            reference_type="teleconsult_session",
            reference_id=session.id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request still succeeds -- failing the user's action because a notification could not be sent would be worse -- but the failure is no longer invisible.
        logger.exception("notification dispatch failed")

    return {
        "status": "accepted" if accepted else "rejected",
        "session_id": session.id,
        "message": "Doctor decision saved",
    }


@router.post("/doctor/sessions/{session_id}/start", response_model=TeleconsultVideoSdkResponse)
def start_session(
    session_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = current_user.id

    session = (
        db.query(TeleconsultSession)
        .join(Patient, Patient.id == TeleconsultSession.patient_id)
        .filter(
            TeleconsultSession.id == session_id,
            TeleconsultSession.doctor_id == int(user_id),
            TeleconsultSession.clinic_id == clinic_id,
        )
        .first()
    )

    if not session:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.SESSION_NOT_FOUND))

    _auto_cancel_elapsed_scheduled_sessions(db, [session])
    if (session.status or "").lower() == "cancelled":
        raise HTTPException(status_code=409, detail="Session window elapsed and was auto-cancelled")

    _assert_session_window_open(session)

    session.status = "in_progress"
    session.started_at = datetime.now(timezone.utc)
    db.commit()

    # Generate Zoom Video SDK token for HOST (role=1)
    session_name = f"teleconsult_{session.id}"
    token = generate_video_sdk_token(
        session_name=session_name,
        role=1,  # Host
        user_identity=str(current_user.id),
        session_key=str(clinic_id),
    )

    if not token:
        raise HTTPException(status_code=503, detail="Video service is temporarily unavailable")

    return {
        "status": "in_progress",
        "session_id": session.id,
        "message": "Session started",
        "video_sdk": {
            "token": token,
            "session_name": session_name,
        },
        "permissions": _build_teleconsult_zoom_permissions(
            is_host=True,
            recording_consent=bool(getattr(session, "recording_consent", False)),
        ),
    }


@router.post("/doctor/sessions/{session_id}/complete", response_model=TeleconsultActionResponse)
def complete_session(
    session_id: int,
    doctor_notes: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = current_user.id

    session = (
        db.query(TeleconsultSession)
        .join(Patient, Patient.id == TeleconsultSession.patient_id)
        .filter(
            TeleconsultSession.id == session_id,
            TeleconsultSession.doctor_id == int(user_id),
            TeleconsultSession.clinic_id == clinic_id,
        )
        .first()
    )

    if not session:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.SESSION_NOT_FOUND))

    session.status = "completed"
    session.ended_at = datetime.now(timezone.utc)
    if session.started_at:
        session.actual_duration_minutes = int(
            (session.ended_at - session.started_at).total_seconds() / 60
        )
    if doctor_notes:
        session.doctor_notes = doctor_notes

    db.commit()

    return {"status": "completed", "session_id": session.id, "message": "Session completed"}


@router.post("/doctor/sessions/{session_id}/recording", response_model=TeleconsultActionResponse)
def update_session_recording(
    session_id: int,
    data: RecordingUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update recording details for a teleconsult session."""
    user_id = current_user.id
    role = current_user.role

    if role != "doctor":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_UPDATE_SESSIONS)
        )

    session = (
        db.query(TeleconsultSession)
        .join(Patient, Patient.id == TeleconsultSession.patient_id)
        .filter(
            TeleconsultSession.id == session_id,
            TeleconsultSession.doctor_id == int(user_id),
            TeleconsultSession.clinic_id == clinic_id,
        )
        .first()
    )

    if not session:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.SESSION_NOT_FOUND))

    session.is_recorded = data.is_recorded
    if data.recording_url is not None:
        session.recording_url = data.recording_url

    db.commit()

    return {"status": "updated", "session_id": session.id, "message": "Recording details saved"}


class TeleconsultCancelRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


@router.post("/patient/sessions/{session_id}/cancel", response_model=TeleconsultActionResponse)
def cancel_teleconsult_session_patient(
    session_id: int,
    data: Optional[TeleconsultCancelRequest] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient cancels their own teleconsult booking.

    Only `pending` and `scheduled` sessions are cancellable from the patient
    side. Once the session enters `in_progress` / `completed` / `cancelled`,
    cancellation is no longer meaningful.
    """
    if current_user.role != "patient":
        raise HTTPException(
            status_code=403,
            detail=get_message(MessageKey.ONLY_PATIENTS_CAN_ACCESS),
        )

    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == int(current_user.id),
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=404,
            detail=get_message(MessageKey.PROFILE_NOT_FOUND),
        )

    session = (
        db.query(TeleconsultSession)
        .filter(
            TeleconsultSession.id == session_id,
            TeleconsultSession.patient_id == patient.id,
            TeleconsultSession.clinic_id == clinic_id,
        )
        .with_for_update()
        .first()
    )
    if not session:
        raise HTTPException(
            status_code=404,
            detail=get_message(MessageKey.SESSION_NOT_FOUND),
        )

    if session.status not in ("pending", "scheduled"):
        raise HTTPException(
            status_code=409,
            detail=f"Session cannot be cancelled in '{session.status}' status",
        )

    session.status = "cancelled"
    reason = data.reason if data else None
    if reason:
        existing_notes = session.doctor_notes or ""
        prefix = f"[patient-cancel] {reason}"
        session.doctor_notes = f"{prefix}\n{existing_notes}".strip() if existing_notes else prefix
    db.commit()

    try:
        from app.services.notification_router import notify

        # Resolve patient_name lazily — failure must not block cancel flow.
        try:
            from app.models.user import User as _U

            _pt = db.query(Patient).filter(Patient.id == session.patient_id).first()
            _u = db.query(_U).filter(_U.id == _pt.user_id).first() if _pt and _pt.user_id else None
            patient_name = getattr(_u, "full_name", None) or f"#{session.patient_id}"
        except Exception:
            patient_name = f"#{session.patient_id}"

        notify(
            db,
            "teleconsult_change",
            doctor_user_id=session.doctor_id,
            template_key="teleconsult_change",
            template_params={
                "patient_name": patient_name,
                "action": "cancelled",
                "appointment_time": session.scheduled_at.isoformat(),
            },
            severity="normal",
            reference_type="teleconsult_session",
            reference_id=session.id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request still succeeds -- failing the user's action because a notification could not be sent would be worse -- but the failure is no longer invisible.
        logger.exception("notification dispatch failed")

    return {
        "status": "cancelled",
        "session_id": session.id,
        "message": "Session cancelled",
    }


@router.patch("/patient/sessions/{session_id}", response_model=TeleconsultActionResponse)
def edit_teleconsult_session_patient(
    session_id: int,
    data: PatientSessionUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient edits their own pending booking (title, scheduled_at, duration)."""
    if current_user.role != "patient":
        raise HTTPException(
            status_code=403,
            detail=get_message(MessageKey.ONLY_PATIENTS_CAN_ACCESS),
        )

    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == int(current_user.id),
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=404,
            detail=get_message(MessageKey.PROFILE_NOT_FOUND),
        )

    session = (
        db.query(TeleconsultSession)
        .filter(
            TeleconsultSession.id == session_id,
            TeleconsultSession.patient_id == patient.id,
            TeleconsultSession.clinic_id == clinic_id,
        )
        .with_for_update()
        .first()
    )
    if not session:
        raise HTTPException(
            status_code=404,
            detail=get_message(MessageKey.SESSION_NOT_FOUND),
        )

    if session.status != "pending":
        raise HTTPException(
            status_code=409,
            detail="Only pending sessions can be edited by the patient",
        )

    update_data = data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(session, key, value)

    db.commit()
    db.refresh(session)

    return {"status": "updated", "session_id": session.id, "message": "Session updated"}


@router.post("/patient/sessions/{session_id}/join", response_model=TeleconsultVideoSdkResponse)
def join_teleconsult_session_patient(
    session_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Endpoint for a patient to join a teleconsultation via Zoom Video SDK.
    Returns the JWT token with participant privileges (role=0), tracking identity.
    """
    # Verify patient ownership
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
        .first()
    )

    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found.")

    session = (
        db.query(TeleconsultSession)
        .filter(
            TeleconsultSession.id == session_id,
            TeleconsultSession.patient_id == patient.id,
            TeleconsultSession.clinic_id == clinic_id,
        )
        .first()
    )

    if not session:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.SESSION_NOT_FOUND))

    _auto_cancel_elapsed_scheduled_sessions(db, [session])
    if (session.status or "").lower() == "cancelled":
        raise HTTPException(status_code=409, detail="Session window elapsed and was auto-cancelled")

    if session.status in ["cancelled", "declined", "completed"]:
        raise HTTPException(
            status_code=400,
            detail="Cannot join a session that is cancelled, declined, or already completed.",
        )

    _assert_session_window_open(session)

    # Generate Zoom Video SDK token for PARTICIPANT (role=0)
    session_name = f"teleconsult_{session.id}"
    token = generate_video_sdk_token(
        session_name=session_name,
        role=0,  # Participant
        user_identity=str(current_user.id),
        session_key=str(clinic_id),
    )

    if not token:
        raise HTTPException(status_code=503, detail="Video service is temporarily unavailable")

    return {
        "status": session.status,
        "session_id": session.id,
        "video_sdk": {
            "token": token,
            "session_name": session_name,
        },
        "permissions": _build_teleconsult_zoom_permissions(
            is_host=False,
            recording_consent=bool(getattr(session, "recording_consent", False)),
        ),
    }


@router.get("/doctor/availability", response_model=List[DoctorAvailabilityResponse])
def get_doctor_availability(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    user_id = current_user.id
    role = current_user.role

    if role != "doctor":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_AVAILABILITY)
        )

    slots = (
        db.query(TeleconsultAvailability)
        .filter(
            TeleconsultAvailability.doctor_id == int(user_id),
            TeleconsultAvailability.is_active == True,
        )
        .all()
    )

    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

    return [
        {
            "id": s.id,
            "day_of_week": s.day_of_week,
            "day_name": days[s.day_of_week],
            "start_time": s.start_time,
            "end_time": s.end_time,
            "slot_duration_minutes": s.slot_duration_minutes,
        }
        for s in slots
    ]


@router.post("/doctor/availability", response_model=StatusResponse)
def set_doctor_availability(
    day_of_week: int = Query(..., ge=0, le=6),
    start_time: str = Query(..., pattern=r"^\d{2}:\d{2}$"),
    end_time: str = Query(..., pattern=r"^\d{2}:\d{2}$"),
    slot_duration_minutes: int = 30,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user_id = current_user.id
    role = current_user.role

    if role != "doctor":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_SET_AVAILABILITY)
        )

    existing = (
        db.query(TeleconsultAvailability)
        .filter(
            TeleconsultAvailability.doctor_id == int(user_id),
            TeleconsultAvailability.day_of_week == day_of_week,
        )
        .first()
    )

    if existing:
        existing.start_time = start_time
        existing.end_time = end_time
        existing.slot_duration_minutes = slot_duration_minutes
        existing.is_active = True
    else:
        existing = TeleconsultAvailability(
            doctor_id=int(user_id),
            day_of_week=day_of_week,
            start_time=start_time,
            end_time=end_time,
            slot_duration_minutes=slot_duration_minutes,
        )
        db.add(existing)

    db.commit()

    return {"status": "saved", "message": "Availability saved"}
