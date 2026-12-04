"""
MDT case conference coordination API (dashboard, sessions, access control, audit).
Extends legacy /mdt/teams and /mdt/meetings without removing them.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, desc, func, or_, text
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.core.db_thread import db_in_thread
from app.core.messages import MessageKey, get_message
from app.db.database import get_db
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import (
    DoctorPatient,
    active_assignment_filter,
)
from app.models.mdt import MdtMeeting, MdtMember, MdtTeam
from app.models.mdt_coordination import (
    MdtCaseAccessRequest,
    MdtCaseAuditEvent,
    MdtCaseConference,
    MdtCaseDecision,
    MdtCaseInvitation,
    MdtCaseMessage,
    MdtCaseParticipant,
    MdtCaseRecommendation,
    MdtDecisionParticipant,
    MdtActionItem,
    MdtPlanChangeProposal,
)
from app.models.notification import Notification
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from app.services.zoom_video_sdk import generate_video_sdk_token
from app.api.endpoints.patient_labs import LabResultOut
from app.api.endpoints.patient_vitals import _to_response as _vital_payload
from app.db.cross_clinic_read import origin_clinic_read, trusted_patient_read
from app.models.clinical_document import ClinicalDocument
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_vital_sign import PatientVitalSign
from app.services.admin_audit import record_phi_read
from app.services.notification_delivery_scope import recipient_delivery_scope
from app.services.patient_chart_service import build_patient_chart

router = APIRouter()

MDT_MEETING_TYPES = {"regular", "urgent", "discharge_planning", "case_review"}
from app.core.storage import StorageUnavailable, mdt_chat_dir
from app.services.doctor_specialty import public_specialty

CHAT_MAX_BYTES = 10 * 1024 * 1024
CHAT_EXTS = {
    "jpg",
    "jpeg",
    "png",
    "gif",
    "webp",
    "pdf",
    "doc",
    "docx",
    "xls",
    "xlsx",
    "txt",
    "csv",
    "zip",
}

ACCESS_SCOPE_ALIASES = {
    "full": "full_case",
    "full_case": "full_case",
    "limited": "limited_clinical_packet",
    "limited_clinical_packet": "limited_clinical_packet",
    "limited_second_opinion": "limited_clinical_packet",
    "anonymized": "anonymized_second_opinion",
    "anonymized_second_opinion": "anonymized_second_opinion",
    "anonymized_teaching": "anonymized_second_opinion",
}

APPROVE_SCOPE_ALIASES = {
    "full": "full_case",
    "limited": "limited_clinical_packet",
    "anonymized": "anonymized_second_opinion",
    **ACCESS_SCOPE_ALIASES,
}


def _normalize_requested_scope(raw: str) -> str:
    k = (raw or "").strip().lower().replace(" ", "_")
    return ACCESS_SCOPE_ALIASES.get(k, k)


def _normalize_approved_scope(raw: str) -> str:
    k = (raw or "").strip().lower().replace(" ", "_")
    return APPROVE_SCOPE_ALIASES.get(k, _normalize_requested_scope(k))


def _audit(
    db: Session,
    *,
    session_id: Optional[int],
    patient_id: Optional[int],
    actor_id: int,
    event_type: str,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    db.add(
        MdtCaseAuditEvent(
            session_id=session_id,
            patient_id=patient_id,
            actor_id=actor_id,
            event_type=event_type,
            details_json=details or {},
        )
    )


def _doctor_may_access_patient(
    db: Session, doctor_user_id: int, patient_id: int, clinic_id: int
) -> bool:
    rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_user_id, patient_id=patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    return rel is not None


INVITED_STATUSES_ACTIVE = ("invited", "delivered", "seen", "accepted")
MDT_INVITATION_TTL_DAYS = 14


def _invitation_for_user(db: Session, session_id: int, user_id: int) -> Optional[MdtCaseInvitation]:
    now = datetime.now(timezone.utc)
    rows = (
        db.query(MdtCaseInvitation)
        .filter(
            MdtCaseInvitation.session_id == session_id,
            MdtCaseInvitation.invited_user_id == user_id,
            MdtCaseInvitation.status.in_(INVITED_STATUSES_ACTIVE),
            MdtCaseInvitation.revoked_at.is_(None),
        )
        .order_by(MdtCaseInvitation.id)
        .all()
    )
    for invitation in rows:
        until = invitation.expires_at
        if until is None:
            return invitation
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        if invitation.status == "accepted":
            # expires_at is the SEND time plus 14 days: how long an invitation waits for
            # an answer. Once accepted, the case's own window governs (spec 2026-09-24 §1),
            # or a case scheduled 20 days out loses every invitee before its meeting.
            session = _session_by_id(db, session_id)
            anchor = (session.scheduled_start or session.created_at) if session else None
            if anchor is not None:
                if anchor.tzinfo is None:
                    anchor = anchor.replace(tzinfo=timezone.utc)
                until = max(until, anchor + timedelta(days=MDT_RECORD_ACCESS_DAYS))
        if until > now:
            return invitation
    return None


def _user_may_access_mdt_session(
    db: Session, s: MdtCaseConference, user: User, request_clinic_id: int
) -> bool:
    if user.role == "admin":
        return False  # system administration is not clinical access (patient_access.py)
    if s.requesting_doctor_id == user.id or (s.owning_doctor_id and s.owning_doctor_id == user.id):
        return True
    invitation = _invitation_for_user(db, s.id, user.id)
    # An invitation opens the case only once accepted. A delivered/seen invitation
    # is a request to take part, surfaced on the dashboard with a safe label so the
    # doctor can decide; it used to open every session route (case packet with the
    # clinical question, recommendations, decisions) before the doctor agreed to
    # join (backend-o3-mdt-external-invite-scope, 2026-09-17).
    if invitation is not None and invitation.status == "accepted":
        return True
    if s.clinic_id == request_clinic_id:
        if _doctor_may_access_patient(db, user.id, s.patient_id, s.clinic_id):
            return True
        if s.team_id:
            m = (
                db.query(MdtMember)
                .filter(
                    MdtMember.team_id == s.team_id,
                    MdtMember.user_id == user.id,
                    MdtMember.is_active == True,
                )
                .first()
            )
            if m:
                return True
    return False


def _verify_mdt_session_access(
    db: Session, s: MdtCaseConference, user: User, request_clinic_id: int
) -> None:
    if _user_may_access_mdt_session(db, s, user, request_clinic_id):
        return
    raise HTTPException(403, detail="Not authorized for this MDT session")


def _session_by_id(db: Session, session_id: int) -> Optional[MdtCaseConference]:
    return db.query(MdtCaseConference).filter(MdtCaseConference.id == session_id).first()


INVITE_REFUSED_CROSS_CLINIC = "cross_clinic_access_not_approved"


def _approval_is_current(request: MdtCaseAccessRequest, now: datetime) -> bool:
    until = request.approved_until
    if until is None:
        return True
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    return until > now


def _invite_refusal(
    db: Session,
    *,
    session_clinic_id: int,
    patient_id: int,
    invite_user_id: int,
) -> Optional[str]:
    """None when this doctor may be invited to a case about this patient, else the reason.

    Eligible:
    - an active member of the session's clinic, or of the patient's own clinic
      (the home team of a patient discussed in a session hosted elsewhere under
      an approved request);
    - a doctor from another clinic holding an APPROVED, UNEXPIRED access request
      for this patient that THEY made, from a clinic they are still an active
      member of, to the patient's clinic.

    The approval is a decision about one named clinician. It previously
    licensed any doctor with any active membership anywhere once any request
    for the patient had been approved, and ignored approved_until.
    """
    patient_clinic_id = db.query(Patient.clinic_id).filter(Patient.id == patient_id).scalar()
    home_clinics = {c for c in (session_clinic_id, patient_clinic_id) if c is not None}
    mem_home = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == invite_user_id,
            DoctorClinicMembership.clinic_id.in_(home_clinics),
            DoctorClinicMembership.status == "active",
        )
        .first()
    )
    if mem_home:
        return None
    approvals = _current_approvals(db, patient_id=patient_id, doctor_id=invite_user_id)
    if any(a.owning_clinic_id == patient_clinic_id for a in approvals):
        return None
    return INVITE_REFUSED_CROSS_CLINIC


def _current_approvals(
    db: Session, *, patient_id: int, doctor_id: Optional[int] = None
) -> List[MdtCaseAccessRequest]:
    """Approved, unexpired access requests for this patient, each made by a doctor
    still an active member of the clinic they asked from; only `doctor_id`'s when given."""
    q = (
        db.query(MdtCaseAccessRequest)
        .join(
            DoctorClinicMembership,
            and_(
                DoctorClinicMembership.doctor_user_id == MdtCaseAccessRequest.requesting_doctor_id,
                DoctorClinicMembership.clinic_id == MdtCaseAccessRequest.requesting_clinic_id,
                DoctorClinicMembership.status == "active",
            ),
        )
        .filter(
            MdtCaseAccessRequest.status == "approved",
            or_(
                MdtCaseAccessRequest.patient_id == patient_id,
                MdtCaseAccessRequest.resolved_patient_id == patient_id,
            ),
        )
    )
    if doctor_id is not None:
        q = q.filter(MdtCaseAccessRequest.requesting_doctor_id == doctor_id)
    now = datetime.now(timezone.utc)
    return [a for a in q.order_by(MdtCaseAccessRequest.id).all() if _approval_is_current(a, now)]


MDT_RECORD_ACCESS_DAYS = 14
_CASE_CLOSED_STATUSES = ("completed", "cancelled")


def _recipient_clinic(db: Session, user_id: int, request_clinic_id: int) -> Optional[int]:
    """None when the recipient belongs to the request's clinic, else a clinic they do belong to."""
    rows = (
        db.query(DoctorClinicMembership.clinic_id, DoctorClinicMembership.is_primary_membership)
        .filter(DoctorClinicMembership.doctor_user_id == user_id, DoctorClinicMembership.status == "active")
        .all()
    )
    if any(clinic == request_clinic_id for clinic, _ in rows):
        return None
    for clinic, _primary in sorted(rows, key=lambda row: not row[1]):
        return clinic
    return None


def _notify(db: Session, notification: Notification, *, recipient_clinic_id: Optional[int]) -> None:
    """Write a notification addressed to someone other than the caller.

    The recipient RLS policy admits a notification row only with app.user_id = its
    recipient and app.clinic_id = a clinic that recipient belongs to; written as the
    caller, POST /sessions answered 500 on staging (2026-09-24). The write runs inside
    recipient_delivery_scope (the app's sanctioned recipient binding) and, for a
    recipient in another clinic, with app.clinic_id pinned to theirs for this flush.
    """
    with recipient_delivery_scope(db, notification.user_id):
        pinned = recipient_clinic_id is not None and db.get_bind().dialect.name == "postgresql"
        previous = db.execute(text("SELECT current_setting('app.clinic_id', true)")).scalar() if pinned else None
        if pinned:
            db.execute(text("SELECT set_config('app.clinic_id', :clinic, true)"), {"clinic": str(int(recipient_clinic_id))})
        try:
            db.add(notification)
            db.flush()
        finally:
            if pinned and db.is_active and db.in_transaction():
                db.execute(text("SELECT set_config('app.clinic_id', :clinic, true)"), {"clinic": previous or ""})


def _record_access(db: Session, s: MdtCaseConference, user: Any) -> Tuple[Optional[str], Optional[int]]:
    """Whether a participant reads the patient's full record (spec 2026-09-24 §1).

    (None, the patient's clinic) when they do, else (reason, None). Call it only for
    a caller `_verify_mdt_session_access` admitted. Under RLS an outside doctor
    cannot see the patient's row, so their clinic comes from the approval; the read
    that follows, pinned to that clinic, is what proves it.
    """
    patient_clinic_id = db.query(Patient.clinic_id).filter(Patient.id == s.patient_id).scalar()
    is_member = patient_clinic_id is not None and (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == user.id,
            DoctorClinicMembership.clinic_id == patient_clinic_id,
            DoctorClinicMembership.status == "active",
        )
        .first()
        is not None
    )
    if not is_member:
        approvals = _current_approvals(db, patient_id=s.patient_id, doctor_id=user.id)
        if not approvals:
            return "outside_access_not_approved", None
        full = [a for a in approvals if _normalize_approved_scope(a.approved_scope or "") == "full_case"]
        if not full:
            return "outside_access_limited", None
        patient_clinic_id = full[0].owning_clinic_id
    if _privacy_rank(s.privacy_level) > 0:
        return "case_limited", None
    if s.closed_at is not None or s.status in _CASE_CLOSED_STATUSES:
        return "case_closed", None
    anchor = s.scheduled_start or s.created_at
    if anchor is not None:
        if anchor.tzinfo is None:
            anchor = anchor.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) >= anchor + timedelta(days=MDT_RECORD_ACCESS_DAYS):
            return "access_expired", None
    return None, patient_clinic_id


def _get_or_create_mdt_team(
    db: Session, *, patient_id: int, clinic_id: int, lead_doctor_id: int
) -> MdtTeam:
    team = (
        db.query(MdtTeam)
        .filter(
            MdtTeam.patient_id == patient_id,
            MdtTeam.clinic_id == clinic_id,
            MdtTeam.is_active == True,
        )
        .first()
    )
    if team:
        return team
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    team = MdtTeam(
        patient_id=patient_id,
        clinic_id=clinic_id,
        team_name=f"MDT Team — {patient_id}",
        lead_doctor_id=lead_doctor_id,
        is_active=True,
    )
    db.add(team)
    db.flush()
    lead = MdtMember(
        team_id=team.id,
        user_id=lead_doctor_id,
        name="Lead",
        role="physician",
        specialty="Lead Physician",
        is_active=True,
    )
    db.add(lead)
    db.flush()
    return team


def _map_meeting_type(conference_type: str, urgency: str) -> str:
    ct = (conference_type or "").lower()
    if urgency == "urgent_today" or "urgent" in ct or "escalation" in ct:
        return "urgent"
    if "discharge" in ct:
        return "discharge_planning"
    if "second" in ct or "opinion" in ct or "review" in ct:
        return "case_review"
    return "regular"


def _patient_safe_label(patient: Patient) -> str:
    return f"Patient #{patient.id}"


class CreateSessionPayload(BaseModel):
    patient_id: int = Field(..., ge=1)
    source_scope: str = Field(..., pattern="^(own_clinic|assigned|external_request)$")
    conference_type: str = Field(..., min_length=2, max_length=80)
    urgency: str = Field(default="routine", pattern="^(routine|within_48h|urgent_today)$")
    scheduled_start: Optional[datetime] = None
    scheduled_end: Optional[datetime] = None
    timezone: str = Field(default="Asia/Tashkent", max_length=64)
    question: Optional[str] = None
    reason_referral: Optional[str] = None
    requested_specialties: Optional[List[str]] = None
    privacy_level: str = Field(default="full_case", max_length=40)
    include_documents: Optional[Dict[str, Any]] = None
    invited_doctor_ids: List[int] = Field(default_factory=list)
    draft: bool = False
    access_request_id: Optional[int] = Field(default=None, ge=1)


class UpdateSessionPayload(BaseModel):
    status: Optional[str] = None
    scheduled_start: Optional[datetime] = None
    scheduled_end: Optional[datetime] = None
    question: Optional[str] = None


class InvitePayload(BaseModel):
    invited_doctor_ids: List[int] = Field(default_factory=list)
    channel: str = Field(default="in_app", max_length=40)


class RespondInvitePayload(BaseModel):
    action: str = Field(..., pattern="^(accept|decline|delegate)$")
    decline_reason: Optional[str] = None
    delegate_to_user_id: Optional[int] = None


class RevokeInvitePayload(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=2000)


class DecisionPayload(BaseModel):
    decision_type: str = Field(..., min_length=2, max_length=80)
    summary: str = Field(..., min_length=1)
    rationale: Optional[str] = None
    owner_user_id: int = Field(..., ge=1)
    due_date: datetime = Field(...)
    linked_plan_id: Optional[int] = None


class RecommendationPayload(BaseModel):
    assessment: str = Field(..., min_length=3, max_length=8000)
    recommendation: str = Field(..., min_length=3, max_length=8000)
    rationale: Optional[str] = Field(default=None, max_length=8000)
    evidence: Optional[List[Dict[str, Any]]] = None
    contraindications: Optional[str] = Field(default=None, max_length=4000)
    confidence: Optional[str] = Field(default=None, max_length=40)
    rehab_plan_modification_suggested: str = Field(default="no", pattern="^(no|yes|uncertain)$")
    follow_up: Optional[str] = Field(default=None, max_length=4000)


class DecisionStancePayload(BaseModel):
    stance: str = Field(..., pattern="^(agree|disagree|abstain|not_responded)$")
    comment: Optional[str] = Field(default=None, max_length=4000)


class ActionItemPayload(BaseModel):
    decision_id: Optional[int] = Field(default=None, ge=1)
    owner_user_id: int = Field(..., ge=1)
    action: str = Field(..., min_length=3, max_length=4000)
    due_date: Optional[datetime] = None


class PlanChangeProposalPayload(BaseModel):
    decision_id: int = Field(..., ge=1)
    current_plan_id: Optional[int] = Field(default=None, ge=1)
    impact: Dict[str, Any] = Field(default_factory=dict)
    clinical_reason: str = Field(..., min_length=3, max_length=8000)


class PlanChangeApprovalPayload(BaseModel):
    approval_note: Optional[str] = Field(default=None, max_length=2000)


class PlanChangeRejectPayload(BaseModel):
    rejection_reason: str = Field(..., min_length=3, max_length=2000)


class CloseSessionPayload(BaseModel):
    summary: Optional[str] = None


class AccessRequestPayload(BaseModel):
    """Cross-clinic access: remote patient identity is opaque text — no silent chart lookup."""

    remote_patient_id: str = Field(..., min_length=1, max_length=120)
    owning_clinic_id: int = Field(..., ge=1)
    remote_clinic: Optional[str] = Field(default=None, max_length=255)
    region: Optional[str] = Field(default=None, max_length=120)
    owning_doctor_id: Optional[int] = Field(default=None, ge=1)
    requested_scope: str = Field(..., max_length=40)
    reason: str = Field(..., min_length=3, max_length=4000)
    clinical_question: str = Field(..., min_length=3, max_length=8000)
    requested_specialty: Optional[str] = Field(default=None, max_length=120)
    urgency: str = Field(..., pattern="^(routine|within_48h|urgent_today)$")
    proposed_start: Optional[datetime] = None
    privacy_level: Optional[str] = Field(default="clinical_packet", max_length=40)

    @field_validator("proposed_start")
    @classmethod
    def proposed_not_in_past(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is None:
            return v
        if v.tzinfo is None:
            v = v.replace(tzinfo=timezone.utc)
        if v < datetime.now(timezone.utc):
            raise ValueError("Proposed time cannot be in the past.")
        return v


class AccessApprovePayload(BaseModel):
    approved_scope: str = Field(..., min_length=3, max_length=40)
    approved_until: Optional[datetime] = None
    note: Optional[str] = Field(default=None, max_length=2000)
    resolved_patient_id: Optional[int] = Field(default=None, ge=1)


class AccessRejectPayload(BaseModel):
    rejection_reason: str = Field(..., min_length=3, max_length=2000)


class AccessClarificationPayload(BaseModel):
    message: str = Field(..., min_length=3, max_length=4000)


class ChatPayload(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)


@router.get("/dashboard")
def mdt_dashboard(
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    """Aggregate today's conferences, pending invites, access requests, live hints."""
    now = datetime.now(timezone.utc)
    start_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_day = start_day + timedelta(days=1)

    q_today = (
        db.query(MdtCaseConference)
        .filter(
            MdtCaseConference.clinic_id == clinic_id,
            MdtCaseConference.scheduled_start >= start_day,
            MdtCaseConference.scheduled_start < end_day,
        )
        .order_by(MdtCaseConference.scheduled_start.asc())
    )
    today_rows = q_today.limit(50).all()

    inv_session_ids = [
        row[0]
        for row in (
            db.query(MdtCaseInvitation.session_id)
            .filter(
                MdtCaseInvitation.invited_user_id == current_user.id,
                MdtCaseInvitation.status.in_(("invited", "delivered", "seen", "accepted")),
            )
            .distinct()
            .all()
        )
    ]
    cross_today = []
    if inv_session_ids:
        cross_today = (
            db.query(MdtCaseConference)
            .filter(
                MdtCaseConference.id.in_(inv_session_ids),
                MdtCaseConference.scheduled_start >= start_day,
                MdtCaseConference.scheduled_start < end_day,
            )
            .order_by(MdtCaseConference.scheduled_start.asc())
            .limit(50)
            .all()
        )

    seen_ids = set()
    merged_today = []
    for s in list(today_rows) + list(cross_today):
        if s.id in seen_ids:
            continue
        seen_ids.add(s.id)
        merged_today.append(s)
    merged_today.sort(key=lambda x: x.scheduled_start or datetime.min.replace(tzinfo=timezone.utc))

    upcoming = (
        db.query(MdtCaseConference)
        .filter(
            or_(MdtCaseConference.clinic_id == clinic_id, MdtCaseConference.id.in_(inv_session_ids)),
            MdtCaseConference.scheduled_start >= end_day,
            MdtCaseConference.scheduled_start < end_day + timedelta(days=30),
            MdtCaseConference.closed_at.is_(None),
            ~MdtCaseConference.status.in_(_CASE_CLOSED_STATUSES),
        )
        .order_by(MdtCaseConference.scheduled_start.asc())
        .limit(50)
        .all()
    )

    pending_inv = (
        db.query(MdtCaseInvitation)
        .filter(
            MdtCaseInvitation.invited_user_id == current_user.id,
            MdtCaseInvitation.status.in_(("invited", "delivered", "seen")),
        )
        .order_by(desc(MdtCaseInvitation.id))
        .limit(50)
        .all()
    )

    access_q = db.query(MdtCaseAccessRequest).filter(
        MdtCaseAccessRequest.status.in_(("pending", "clarification_requested"))
    )
    access_q = access_q.filter(
        or_(
            MdtCaseAccessRequest.owning_doctor_id == current_user.id,
            MdtCaseAccessRequest.owning_clinic_id == clinic_id,
            MdtCaseAccessRequest.requesting_doctor_id == current_user.id,
        )
    )
    pending_access = access_q.order_by(desc(MdtCaseAccessRequest.created_at)).limit(50).all()

    live = [
        s
        for s in merged_today
        if s.status in ("scheduled", "invitations_sent", "accepted", "live_now")
        and s.scheduled_start
        and s.scheduled_start <= now + timedelta(minutes=10)
    ]

    decision_visibility = [
        MdtCaseDecision.owner_user_id == current_user.id,
        MdtCaseConference.requesting_doctor_id == current_user.id,
    ]
    decision_visibility.append(MdtCaseConference.clinic_id == clinic_id)
    decisions_pending = (
        db.query(func.count(MdtCaseDecision.id))
        .join(MdtCaseConference, MdtCaseConference.id == MdtCaseDecision.session_id)
        .filter(MdtCaseDecision.status == "open", or_(*decision_visibility))
        .scalar()
        or 0
    )

    return {
        "today_meetings": [_serialize_session(db, s) for s in merged_today],
        "upcoming_meetings": [_serialize_session(db, s) for s in upcoming],
        "pending_invitations": [_serialize_invitation(db, i) for i in pending_inv],
        "pending_access_requests": [_serialize_access(db, a) for a in pending_access],
        "live_meetings": [_serialize_session(db, s) for s in live],
        "completed_recent": [],
        "decisions_pending": int(decisions_pending),
        **_mdt_reminder_readiness(db),
    }


def _mdt_reminder_readiness(db=None) -> dict:
    """Report what the scheduler is actually running, not a fixed string.

    This used to be a literal `"not_configured"` plus a note saying all three
    reminders needed wiring. It understated (the 10-minute and 1-hour jobs were
    running) and overstated (it named a 24-hour reminder that did not exist), and
    it would have said exactly the same thing whether three jobs were registered
    or none. A readiness field that never looks is not evidence of readiness.

    Derived from MDT_REMINDER_JOBS — the single registry mapping each expected
    lead time to the job id that implements it — checked against the scheduler's
    live job table. Degrades to "unknown" rather than claiming readiness if the
    scheduler cannot be inspected (e.g. a worker process that runs no jobs).
    """
    from app.services.notification_jobs import MDT_REMINDER_JOBS

    try:
        from app.services.background_scheduler import _SCHEDULER_LOCK_ID, scheduler

        registered = {j.id for j in scheduler.get_jobs()}
    except Exception:
        return {
            "notification_status": "unknown",
            "notification_leads": {},
            "notification_note": "Reminder readiness could not be determined from this process.",
        }

    # This process is not the scheduler. Production runs four workers behind a
    # Postgres advisory lock, so three of them legitimately hold no jobs — asking
    # only this process turns a cluster fact into a 1-in-4 coin flip.
    #
    # The lock the scheduler uses to elect its leader is the cluster-wide answer:
    # if any session holds it, the scheduler is alive in a sibling worker running
    # this same build, which registers this same job set. Reading pg_locks takes
    # no lock and has no side effect.
    if not registered and db is not None:
        try:
            from sqlalchemy import text

            leader_alive = db.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks "
                    "WHERE locktype = 'advisory' AND objid = :lock_id AND granted)"
                ),
                {"lock_id": _SCHEDULER_LOCK_ID},
            ).scalar()
        except Exception:
            leader_alive = None
        if leader_alive:
            registered = set(MDT_REMINDER_JOBS.values())

    leads = {
        _LEAD_LABEL[minutes]: ("configured" if job_id in registered else "missing")
        for minutes, job_id in sorted(MDT_REMINDER_JOBS.items(), reverse=True)
    }
    missing = [k for k, v in leads.items() if v == "missing"]
    if not registered:
        status, note = "unknown", "No scheduler jobs are registered in this process."
    elif missing:
        status = "partial"
        note = "Reminders not scheduled: " + ", ".join(missing) + "."
    else:
        status = "configured"
        note = "All MDT meeting reminders are scheduled."
    return {
        "notification_status": status,
        "notification_leads": leads,
        "notification_note": note,
    }


# Display labels for the reminder lead times, kept beside the readiness reader
# that is their only consumer.
_LEAD_LABEL = {1440: "24h", 60: "60m", 10: "10m"}


def _privacy_rank(val: Optional[str]) -> int:
    v = (val or "").lower()
    if "anonym" in v:
        return 2
    if "limited" in v or "clinical_packet" in v:
        return 1
    return 0


def _cap_privacy(access_scope: Optional[str], form_privacy: str) -> str:
    r = max(_privacy_rank(access_scope), _privacy_rank(form_privacy))
    if r >= 2:
        return "anonymized_second_opinion"
    if r >= 1:
        return "limited_clinical_packet"
    return "full_case"


def _access_timeline(a: MdtCaseAccessRequest) -> List[Dict[str, Any]]:
    """Ordered clinical stages for UI (labels translated on frontend by stage id)."""
    stages: List[Dict[str, Any]] = [
        {
            "id": "requested",
            "at": a.created_at.isoformat() if a.created_at else None,
            "complete": True,
        },
        {
            "id": "sent_to_owning_clinic",
            "at": a.created_at.isoformat() if a.created_at else None,
            "complete": True,
        },
    ]
    if a.status in ("pending", "clarification_requested"):
        stages.append(
            {
                "id": "awaiting_approval",
                "at": None,
                "complete": False,
                "current": True,
            }
        )
    else:
        stages.append(
            {
                "id": "awaiting_approval",
                "at": a.decided_at.isoformat() if a.decided_at else None,
                "complete": True,
            }
        )
    if a.status == "approved":
        stages.append(
            {
                "id": "approved",
                "at": a.decided_at.isoformat() if a.decided_at else None,
                "complete": True,
                "approved_scope": _normalize_approved_scope(a.approved_scope or ""),
            }
        )
    elif a.status == "rejected":
        stages.append(
            {
                "id": "rejected",
                "at": a.decided_at.isoformat() if a.decided_at else None,
                "complete": True,
            }
        )
    elif a.status == "clarification_requested":
        stages.append(
            {
                "id": "clarification_requested",
                "at": a.decided_at.isoformat() if a.decided_at else None,
                "complete": False,
            }
        )

    stages.append(
        {
            "id": "case_packet_available",
            "at": a.decided_at.isoformat() if a.status == "approved" and a.decided_at else None,
            "complete": a.status == "approved",
        }
    )
    stages.append(
        {"id": "conference_can_be_scheduled", "at": None, "complete": a.status == "approved"}
    )
    return stages


def _access_case_packet_preview(db: Session, a: MdtCaseAccessRequest) -> Dict[str, Any]:
    if a.status != "approved":
        return {"available": False}
    pid = a.resolved_patient_id or a.patient_id
    if not pid:
        return {"available": False, "needs_patient_link": True}
    patient = db.query(Patient).filter(Patient.id == pid).first()
    if not patient or patient.clinic_id != a.owning_clinic_id:
        return {"available": False, "needs_patient_link": True}
    scope = _normalize_approved_scope(a.approved_scope or "")
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.patient_id == pid)
        .order_by(desc(RehabPlan.created_at))
        .first()
    )
    preview: Dict[str, Any] = {
        "available": True,
        "patient_label": _patient_safe_label(patient),
        "remote_identifier": a.remote_patient_identifier,
        "approved_scope": scope,
        "clinical_question": a.clinical_question,
    }
    if scope == "anonymized_second_opinion":
        preview["patient_label"] = "Anonymized second-opinion case"
        preview["diagnosis_available"] = False
        preview["rehab_phase"] = None
        preview["medications_summary_available"] = False
        preview["safety_alerts_available"] = False
        preview["documents_included"] = False
    elif scope == "limited_clinical_packet":
        preview["diagnosis_available"] = bool(patient.diagnosis)
        preview["rehab_phase"] = plan.status if plan else None
        preview["medications_summary_available"] = False
        preview["safety_alerts_available"] = False
        preview["documents_included"] = False
    else:
        preview["diagnosis_available"] = bool(patient.diagnosis)
        preview["rehab_phase"] = plan.status if plan else None
        preview["medications_summary_available"] = True
        preview["safety_alerts_available"] = True
        preview["documents_included"] = True
    return preview


def _doctor_labels(db: Session, user_ids: List[int]) -> Dict[int, Dict[str, Optional[str]]]:
    """Name and clinic per doctor id; the clinic is their primary active membership's."""
    if not user_ids:
        return {}
    names = {u.id: u.full_name for u in db.query(User).filter(User.id.in_(user_ids)).all()}
    rows = (
        db.query(DoctorClinicMembership.doctor_user_id, Clinic.name, DoctorClinicMembership.is_primary_membership)
        .join(Clinic, Clinic.id == DoctorClinicMembership.clinic_id)
        .filter(DoctorClinicMembership.doctor_user_id.in_(user_ids), DoctorClinicMembership.status == "active")
        .all()
    )
    clinics: Dict[int, Optional[str]] = {}
    for doctor_id, clinic_name, _primary in sorted(rows, key=lambda row: not row[2]):
        clinics.setdefault(doctor_id, clinic_name)
    return {uid: {"name": names.get(uid), "clinic_name": clinics.get(uid)} for uid in user_ids}


def _serialize_session(db: Session, s: MdtCaseConference) -> Dict[str, Any]:
    p = db.query(Patient).filter(Patient.id == s.patient_id).first()
    invs = db.query(MdtCaseInvitation).filter(MdtCaseInvitation.session_id == s.id).all()
    labels = _doctor_labels(db, [i.invited_user_id for i in invs])
    req_u = db.query(User).filter(User.id == s.requesting_doctor_id).first()
    return {
        "session_id": s.id,
        "patient_id": s.patient_id,
        "patient_label": _patient_safe_label(p) if p else str(s.patient_id),
        "status": s.status,
        "conference_type": s.conference_type,
        "urgency": s.urgency,
        "scheduled_start": s.scheduled_start.isoformat() if s.scheduled_start else None,
        "scheduled_end": s.scheduled_end.isoformat() if s.scheduled_end else None,
        "timezone": s.tz,
        "team_id": s.team_id,
        "mdt_meeting_id": s.mdt_meeting_id,
        "source_scope": s.source_scope,
        "requesting_doctor_id": s.requesting_doctor_id,
        "requesting_doctor_name": req_u.full_name if req_u else None,
        "invitations": [
            {"user_id": i.invited_user_id, "status": i.status, **labels.get(i.invited_user_id, {})}
            for i in invs
        ],
    }


def _serialize_invitation(db: Session, i: MdtCaseInvitation) -> Dict[str, Any]:
    sess = db.query(MdtCaseConference).filter(MdtCaseConference.id == i.session_id).first()
    u = db.query(User).filter(User.id == i.invited_user_id).first()
    req_u = db.query(User).filter(User.id == sess.requesting_doctor_id).first() if sess else None
    return {
        "invitation_id": i.id,
        "session_id": i.session_id,
        "invited_user_id": i.invited_user_id,
        "invited_name": u.full_name if u else None,
        "status": i.status,
        "channel": i.channel,
        "delivered_at": i.delivered_at.isoformat() if i.delivered_at else None,
        "seen_at": i.seen_at.isoformat() if i.seen_at else None,
        "urgency": sess.urgency if sess else None,
        "requesting_doctor_name": req_u.full_name if req_u else None,
        "scheduled_start": sess.scheduled_start.isoformat()
        if sess and sess.scheduled_start
        else None,
        "session": _serialize_session(db, sess) if sess else None,
    }


def _serialize_access(db: Session, a: MdtCaseAccessRequest) -> Dict[str, Any]:
    rq = db.query(User).filter(User.id == a.requesting_doctor_id).first()
    ow = (
        db.query(User).filter(User.id == a.owning_doctor_id).first() if a.owning_doctor_id else None
    )
    oc = db.query(Clinic).filter(Clinic.id == a.owning_clinic_id).first()
    rc = db.query(Clinic).filter(Clinic.id == a.requesting_clinic_id).first()
    return {
        "request_id": a.id,
        "patient_id": a.patient_id,
        "resolved_patient_id": a.resolved_patient_id,
        "remote_patient_id": a.remote_patient_identifier,
        "status": a.status,
        "requested_scope": a.requested_scope,
        "approved_scope": a.approved_scope,
        "reason": a.reason,
        "clinical_question": a.clinical_question,
        "requested_specialty": a.requested_specialty,
        "urgency": a.urgency,
        "proposed_start": a.proposed_start.isoformat() if a.proposed_start else None,
        "privacy_level": a.privacy_level,
        "region": a.region,
        "remote_clinic_label": a.remote_clinic_label,
        "requesting_doctor_id": a.requesting_doctor_id,
        "requesting_doctor_name": rq.full_name if rq else None,
        "requesting_clinic_name": rc.name if rc else None,
        "owning_doctor_id": a.owning_doctor_id,
        "owning_doctor_name": ow.full_name if ow else None,
        "owning_clinic_id": a.owning_clinic_id,
        "owning_clinic_name": oc.name if oc else None,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "decided_at": a.decided_at.isoformat() if a.decided_at else None,
        "timeline": _access_timeline(a),
        "case_packet_preview": _access_case_packet_preview(db, a),
    }


@router.post("/sessions")
def create_mdt_session(
    payload: CreateSessionPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    patient = db.query(Patient).filter(Patient.id == payload.patient_id).first()
    if not patient:
        raise HTTPException(404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    approved_row: Optional[MdtCaseAccessRequest] = None

    if payload.source_scope != "external_request":
        if patient.clinic_id != clinic_id:
            raise HTTPException(403, detail="Patient is not in the current clinic context")
        if not _doctor_may_access_patient(
            db, current_user.id, payload.patient_id, clinic_id
        ):
            raise HTTPException(403, detail="No assignment to this patient in current clinic")
    else:
        q_ar = db.query(MdtCaseAccessRequest).filter(
            MdtCaseAccessRequest.requesting_doctor_id == current_user.id,
            MdtCaseAccessRequest.status == "approved",
            or_(
                MdtCaseAccessRequest.resolved_patient_id == payload.patient_id,
                MdtCaseAccessRequest.patient_id == payload.patient_id,
            ),
        )
        if payload.access_request_id:
            q_ar = q_ar.filter(MdtCaseAccessRequest.id == payload.access_request_id)
        now_ar = datetime.now(timezone.utc)
        approved_row = next(
            (
                row
                for row in q_ar.order_by(desc(MdtCaseAccessRequest.decided_at)).all()
                if _approval_is_current(row, now_ar)
            ),
            None,
        )
        if not approved_row:
            raise HTTPException(
                409,
                detail="Approved cross-clinic access is required before scheduling for this patient.",
            )

    if payload.draft:
        if payload.source_scope == "external_request":
            raise HTTPException(422, detail="Draft saving is not available for external patients.")
        team = _get_or_create_mdt_team(
            db,
            patient_id=payload.patient_id,
            clinic_id=patient.clinic_id,
            lead_doctor_id=current_user.id,
        )
        own_rel = (
            db.query(DoctorPatient)
            .filter(
                active_assignment_filter(patient_id=payload.patient_id, clinic_id=patient.clinic_id)
            )
            .first()
        )
        owning = own_rel.doctor_id if own_rel else team.lead_doctor_id
        priv = payload.privacy_level
        conf = MdtCaseConference(
            patient_id=payload.patient_id,
            clinic_id=clinic_id,
            team_id=team.id,
            requesting_doctor_id=current_user.id,
            owning_doctor_id=owning,
            source_scope=payload.source_scope,
            conference_type=payload.conference_type,
            urgency=payload.urgency,
            status="draft",
            scheduled_start=None,
            scheduled_end=None,
            tz=payload.timezone,
            question=payload.question,
            reason_referral=payload.reason_referral,
            requested_specialties=payload.requested_specialties or [],
            privacy_level=priv,
            include_documents=payload.include_documents or {},
        )
        db.add(conf)
        db.flush()
        _audit(
            db,
            session_id=conf.id,
            patient_id=patient.id,
            actor_id=current_user.id,
            event_type="session_draft_saved",
            details={"source_scope": payload.source_scope},
        )
        db.commit()
        db.refresh(conf)
        return {
            "session": _serialize_session(db, conf),
            "notifications_queued": 0,
            "notification_delivery": "not_applicable",
            "notification_status": "not_applicable",
        }

    if not payload.scheduled_start:
        raise HTTPException(
            422, detail="Date and time are required to schedule the case conference."
        )
    if not payload.timezone or not str(payload.timezone).strip():
        raise HTTPException(422, detail="Timezone is required.")
    qtxt = (payload.question or "").strip()
    if not qtxt:
        raise HTTPException(422, detail="Clinical question is required.")
    rtxt = (payload.reason_referral or "").strip()
    if not rtxt:
        raise HTTPException(422, detail="Reason for referral is required.")
    if not payload.invited_doctor_ids:
        raise HTTPException(422, detail="Select at least one clinician to invite.")

    scheduled_start = payload.scheduled_start
    if scheduled_start.tzinfo is None:
        scheduled_start = scheduled_start.replace(tzinfo=timezone.utc)
    if scheduled_start < datetime.now(timezone.utc):
        raise HTTPException(422, detail="Start time cannot be in the past.")

    privacy_effective = payload.privacy_level
    if approved_row:
        privacy_effective = _cap_privacy(approved_row.approved_scope, payload.privacy_level)

    team = _get_or_create_mdt_team(
        db,
        patient_id=payload.patient_id,
        clinic_id=patient.clinic_id,
        lead_doctor_id=current_user.id,
    )

    own_rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(patient_id=payload.patient_id, clinic_id=patient.clinic_id)
        )
        .first()
    )
    owning = own_rel.doctor_id if own_rel else team.lead_doctor_id
    mt = _map_meeting_type(payload.conference_type, payload.urgency)
    status = "scheduled"

    conf = MdtCaseConference(
        patient_id=payload.patient_id,
        clinic_id=clinic_id,
        team_id=team.id,
        requesting_doctor_id=current_user.id,
        owning_doctor_id=owning,
        source_scope=payload.source_scope,
        conference_type=payload.conference_type,
        urgency=payload.urgency,
        status=status,
        scheduled_start=payload.scheduled_start,
        scheduled_end=payload.scheduled_end,
        tz=payload.timezone,
        question=qtxt,
        reason_referral=rtxt,
        requested_specialties=payload.requested_specialties or [],
        privacy_level=privacy_effective,
        include_documents=payload.include_documents or {},
    )
    db.add(conf)
    db.flush()

    md_type = mt if mt in MDT_MEETING_TYPES else "regular"
    dur_min = 45
    if payload.scheduled_end and payload.scheduled_start:
        dur_min = max(
            5, int((payload.scheduled_end - payload.scheduled_start).total_seconds() // 60)
        )
    meeting = MdtMeeting(
        team_id=team.id,
        meeting_date=payload.scheduled_start,
        meeting_type=md_type,
        agenda=qtxt or rtxt,
        duration_minutes=min(180, dur_min),
        invited_user_ids=[],
        created_by=current_user.id,
        status="scheduled",
    )
    db.add(meeting)
    db.flush()
    conf.mdt_meeting_id = meeting.id

    db.flush()
    _audit(
        db,
        session_id=conf.id,
        patient_id=patient.id,
        actor_id=current_user.id,
        event_type="conference_scheduled",
        details={"source_scope": payload.source_scope},
    )

    notified = 0
    refused: List[Dict[str, Any]] = []
    for uid in payload.invited_doctor_ids:
        if uid == current_user.id:
            continue
        refusal = _invite_refusal(
            db,
            session_clinic_id=clinic_id,
            patient_id=payload.patient_id,
            invite_user_id=uid,
        )
        if refusal:
            refused.append({"user_id": uid, "reason": refusal})
            continue
        existing_invite = _invitation_for_user(db, conf.id, uid)
        if existing_invite:
            continue
        inv = MdtCaseInvitation(
            session_id=conf.id,
            invited_user_id=uid,
            invited_by=current_user.id,
            status="delivered",
            channel="in_app",
            expires_at=datetime.now(timezone.utc) + timedelta(days=MDT_INVITATION_TTL_DAYS),
            delivered_at=datetime.now(timezone.utc),
        )
        db.add(inv)
        _notify(
            db,
            Notification(
                user_id=uid,
                title="Case conference invitation",
                body=f"You were invited to a case conference for {_patient_safe_label(patient)}.",
                notification_type="mdt_case_session",
                priority="high" if payload.urgency == "urgent_today" else "normal",
                reference_type="mdt_case_session",
                reference_id=conf.id,
                status="pending",
            ),
            recipient_clinic_id=_recipient_clinic(db, uid, clinic_id),
        )
        notified += 1
        mt_row = db.query(MdtMeeting).filter(MdtMeeting.id == meeting.id).first()
        if mt_row:
            ids = list(mt_row.invited_user_ids or [])
            if uid not in ids:
                ids.append(uid)
            mt_row.invited_user_ids = ids
        _audit(
            db,
            session_id=conf.id,
            patient_id=patient.id,
            actor_id=current_user.id,
            event_type="invitation_sent",
            details={"invited_user_id": uid},
        )

    db.commit()
    db.refresh(conf)
    return {
        "session": _serialize_session(db, conf),
        "notifications_queued": notified,
        "notification_delivery": "queued_in_app",
        "notification_status": "queued" if notified else "not_configured",
        # Invitees who were NOT invited, with the reason. Previously dropped
        # silently with 200, so the clinician believed they had been invited.
        "refused_invitees": refused,
    }


@router.get("/sessions/{session_id}")
def get_mdt_session(
    session_id: int,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)
    return {"session": _serialize_session(db, s), "audit_tail": _recent_audit(db, session_id)}


def _recent_audit(db: Session, session_id: int, limit: int = 30) -> List[Dict[str, Any]]:
    rows = (
        db.query(MdtCaseAuditEvent)
        .filter(MdtCaseAuditEvent.session_id == session_id)
        .order_by(desc(MdtCaseAuditEvent.created_at))
        .limit(limit)
        .all()
    )
    return [
        {
            "id": r.id,
            "event_type": r.event_type,
            "actor_id": r.actor_id,
            "details": r.details_json,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.patch("/sessions/{session_id}")
def update_mdt_session(
    session_id: int,
    payload: UpdateSessionPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    if s.clinic_id != clinic_id:
        raise HTTPException(404, detail="Session not found")
    if s.requesting_doctor_id != current_user.id:
        raise HTTPException(403, detail="Only requesting doctor may update")

    if payload.status:
        s.status = payload.status
    if payload.scheduled_start:
        s.scheduled_start = payload.scheduled_start
    if payload.scheduled_end:
        s.scheduled_end = payload.scheduled_end
    if payload.question is not None:
        s.question = payload.question

    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="session_updated",
        details={},
    )
    db.commit()
    db.refresh(s)
    return {"session": _serialize_session(db, s)}


@router.post("/sessions/{session_id}/invite")
def invite_mdt_doctors(
    session_id: int,
    payload: InvitePayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    if s.clinic_id != clinic_id:
        raise HTTPException(404, detail="Session not found")
    patient = db.query(Patient).filter(Patient.id == s.patient_id).first()
    count = 0
    refused: List[Dict[str, Any]] = []
    for uid in payload.invited_doctor_ids:
        if uid == current_user.id:
            continue
        refusal = _invite_refusal(
            db,
            session_clinic_id=clinic_id,
            patient_id=s.patient_id,
            invite_user_id=uid,
        )
        if refusal:
            refused.append({"user_id": uid, "reason": refusal})
            continue
        existing_invite = _invitation_for_user(db, s.id, uid)
        if existing_invite:
            continue
        inv = MdtCaseInvitation(
            session_id=s.id,
            invited_user_id=uid,
            invited_by=current_user.id,
            status="delivered",
            channel=payload.channel,
            expires_at=datetime.now(timezone.utc) + timedelta(days=MDT_INVITATION_TTL_DAYS),
            delivered_at=datetime.now(timezone.utc),
        )
        db.add(inv)
        _notify(
            db,
            Notification(
                user_id=uid,
                title="MDT invitation",
                body=f"Invitation: MDT session #{s.id} — {_patient_safe_label(patient) if patient else s.patient_id}",
                notification_type="mdt_case_session",
                priority="normal",
                reference_type="mdt_case_session",
                reference_id=s.id,
                status="pending",
            ),
            recipient_clinic_id=_recipient_clinic(db, uid, clinic_id),
        )
        count += 1
    if count:
        # Only when someone was actually invited; a fully refused batch must not
        # present the session as having invitations out.
        s.status = "invitations_sent"
    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="invites_sent",
        details={"count": count},
    )
    db.commit()
    return {
        "notifications_queued": count,
        "notification_delivery": "queued_in_app",
        "refused_invitees": refused,
    }


@router.post("/invitations/{invitation_id}/respond")
def respond_mdt_invitation(
    invitation_id: int,
    payload: RespondInvitePayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    inv = db.query(MdtCaseInvitation).filter(MdtCaseInvitation.id == invitation_id).first()
    if not inv or inv.invited_user_id != current_user.id:
        raise HTTPException(404, detail="Invitation not found")
    sess = _session_by_id(db, inv.session_id)
    if not sess:
        raise HTTPException(404, detail="Session not found")
    now = datetime.now(timezone.utc)
    if inv.revoked_at is not None or inv.status == "revoked":
        raise HTTPException(403, detail="Invitation has been revoked")
    if inv.expires_at is not None:
        exp = inv.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp <= now:
            inv.status = "expired"
            inv.responded_at = now
            _audit(
                db,
                session_id=sess.id,
                patient_id=sess.patient_id,
                actor_id=current_user.id,
                event_type="invitation_expired",
                details={"invitation_id": invitation_id},
            )
            db.commit()
            raise HTTPException(403, detail="Invitation has expired")

    inv.responded_at = now
    if payload.action == "accept":
        inv.status = "accepted"
        sess.status = "accepted"
        participant = (
            db.query(MdtCaseParticipant)
            .filter(
                MdtCaseParticipant.session_id == sess.id,
                MdtCaseParticipant.user_id == current_user.id,
                MdtCaseParticipant.left_at.is_(None),
            )
            .first()
        )
        if not participant:
            doctor = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()
            member = (
                db.query(DoctorClinicMembership)
                .filter(
                    DoctorClinicMembership.doctor_user_id == current_user.id,
                    DoctorClinicMembership.status == "active",
                )
                .order_by(DoctorClinicMembership.is_primary_membership.desc())
                .first()
            )
            db.add(
                MdtCaseParticipant(
                    session_id=sess.id,
                    user_id=current_user.id,
                    role=current_user.role,
                    specialty=public_specialty(doctor.specialty if doctor else None),
                    clinic_id=member.clinic_id if member else clinic_id,
                    invitation_status="accepted",
                    joined_at=now,
                )
            )
    elif payload.action == "decline":
        inv.status = "declined"
        inv.decline_reason = payload.decline_reason
    else:
        inv.status = "delegated"
        inv.delegated_to_user_id = payload.delegate_to_user_id

    _audit(
        db,
        session_id=sess.id,
        patient_id=sess.patient_id,
        actor_id=current_user.id,
        event_type=f"invitation_{payload.action}",
        details={},
    )
    db.commit()
    return {"status": inv.status}


@router.post("/invitations/{invitation_id}/revoke")
def revoke_mdt_invitation(
    invitation_id: int,
    payload: RevokeInvitePayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    inv = db.query(MdtCaseInvitation).filter(MdtCaseInvitation.id == invitation_id).first()
    if not inv:
        raise HTTPException(404, detail="Invitation not found")
    sess = _session_by_id(db, inv.session_id)
    if not sess:
        raise HTTPException(404, detail="Session not found")
    if sess.clinic_id != clinic_id:
        raise HTTPException(404, detail="Invitation not found")
    if sess.requesting_doctor_id != current_user.id:
        raise HTTPException(403, detail="Only the requesting doctor may revoke invitations")
    now = datetime.now(timezone.utc)
    inv.status = "revoked"
    inv.revoked_at = now
    inv.revoked_by_user_id = current_user.id
    participant = (
        db.query(MdtCaseParticipant)
        .filter(
            MdtCaseParticipant.session_id == sess.id,
            MdtCaseParticipant.user_id == inv.invited_user_id,
            MdtCaseParticipant.left_at.is_(None),
        )
        .first()
    )
    if participant:
        participant.left_at = now
        participant.invitation_status = "revoked"
    _audit(
        db,
        session_id=sess.id,
        patient_id=sess.patient_id,
        actor_id=current_user.id,
        event_type="invitation_revoked",
        details={"invitation_id": invitation_id, "reason": (payload.reason or "")[:500]},
    )
    db.commit()
    return {"status": "revoked"}


@router.post("/sessions/{session_id}/join")
def join_mdt_session_coord(
    session_id: int,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    from app.api.endpoints.mdt import _verify_mdt_access

    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)

    if s.team_id:
        try:
            _verify_mdt_access(db, s.team_id, current_user, clinic_id)
        except HTTPException:
            if not _invitation_for_user(db, s.id, current_user.id):
                raise

    if s.closed_at is not None or s.status in _CASE_CLOSED_STATUSES:
        return {"join_allowed": False, "reason": "closed", "session_id": s.id}

    now = datetime.now(timezone.utc)
    if not s.scheduled_start:
        return {
            "join_allowed": False,
            "reason": "not_scheduled",
            "scheduled_start": None,
            "session_id": s.id,
        }
    sched = s.scheduled_start
    if sched.tzinfo is None:
        sched = sched.replace(tzinfo=timezone.utc)
    window_open = sched - timedelta(minutes=15)
    if now < window_open:
        return {
            "join_allowed": False,
            "reason": "too_early",
            "scheduled_start": s.scheduled_start.isoformat() if s.scheduled_start else None,
            "opens_at": window_open.isoformat(),
            "session_id": s.id,
        }

    if not s.mdt_meeting_id:
        return {
            "join_allowed": False,
            "reason": "no_meeting_linked",
            "session_id": s.id,
        }

    meeting = db.query(MdtMeeting).filter(MdtMeeting.id == s.mdt_meeting_id).first()
    if not meeting:
        return {
            "join_allowed": False,
            "reason": "meeting_missing",
            "session_id": s.id,
        }

    session_name = f"mdt_{meeting.id}"
    is_host = meeting.created_by == current_user.id
    token = generate_video_sdk_token(
        session_name=session_name,
        role=1 if is_host else 0,
        user_identity=str(current_user.id),
        # One key per case: Zoom admits only attendees whose key matches the host's,
        # and an outside doctor's own clinic id would not.
        session_key=f"mdt-{s.id}",
        webrtc=True,
    )
    if not token:
        return {
            "join_allowed": False,
            "reason": "video_unavailable",
            "session_id": s.id,
        }

    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="participant_joined",
        details={"meeting_id": meeting.id},
    )
    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="join_video",
        details={},
    )
    db.commit()

    return {
        "join_allowed": True,
        "session_id": s.id,
        "team_id": s.team_id,
        "meeting_id": meeting.id,
        "display_name": (getattr(current_user, "full_name", None) or "").strip() or f"#{current_user.id}",
        "video_sdk": {"token": token, "session_name": session_name},
        "permissions": {
            "can_use_microphone": True,
            "can_use_camera": True,
            "can_share_screen": True,
            "can_record": is_host,
        },
    }


@router.get("/sessions/{session_id}/case-packet")
def get_case_packet(
    session_id: int,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)

    patient = db.query(Patient).filter(Patient.id == s.patient_id).first()
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.patient_id == s.patient_id)
        .order_by(desc(RehabPlan.created_at))
        .first()
    )
    reason, _ = _record_access(db, s, current_user)
    redact = reason is not None
    packet: Dict[str, Any] = {
        "patient_label": _patient_safe_label(patient) if patient else str(s.patient_id),
        "privacy_level": s.privacy_level,
        "question_for_mdt": s.question,
        "reason_referral": None if redact else s.reason_referral,
        "include_documents": {} if redact else (s.include_documents or {}),
    }
    if not redact:
        packet["diagnosis_available"] = bool(patient and patient.diagnosis)
        packet["rehab_plan_id"] = plan.id if plan else None
        packet["plan_status"] = plan.status if plan else None
    else:
        packet["clinical_detail_redacted"] = True
        packet["diagnosis_available"] = False
        packet["rehab_plan_id"] = None
        packet["plan_status"] = None
    s.case_packet_json = packet
    db.commit()
    return {"case_packet": packet}


_RECORD_ROWS = 50


def _patient_record_payload(
    db: Session, patient: Patient, *, doctor_id: int, lang: Optional[str], alerts_db: Session
) -> Dict[str, Any]:
    """The record an MDT participant reads, from the builders the treating doctor's screens use."""
    user = db.get(User, patient.user_id) if patient.user_id else None
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.patient_id == patient.id, RehabPlan.is_current_version.is_(True))
        .order_by(desc(RehabPlan.created_at))
        .first()
    )
    exercises = (
        []
        if plan is None
        else db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan.id, PlanExercise.is_active.is_(True))
        .order_by(PlanExercise.phase_number, PlanExercise.id)
        .all()
    )
    labs = (
        db.query(PatientLabResult)
        .filter(PatientLabResult.patient_id == patient.id, PatientLabResult.is_current.is_(True))
        .order_by(desc(PatientLabResult.collected_at), desc(PatientLabResult.id))
        .limit(_RECORD_ROWS)
        .all()
    )
    vitals = (
        db.query(PatientVitalSign)
        .filter(PatientVitalSign.patient_id == patient.id)
        .order_by(desc(PatientVitalSign.recorded_at))
        .limit(_RECORD_ROWS)
        .all()
    )
    documents = (
        db.query(ClinicalDocument)
        .filter(ClinicalDocument.patient_id == patient.id)
        .order_by(desc(ClinicalDocument.created_at))
        .limit(_RECORD_ROWS)
        .all()
    )
    return {
        "available": True,
        "patient": {
            "id": patient.id,
            "name": ((user.full_name or "").strip() or None) if user else None,
            "date_of_birth": patient.date_of_birth.isoformat() if patient.date_of_birth else None,
        },
        "chart": build_patient_chart(
            db, patient, patient.clinic_id, doctor_id=doctor_id, lang=lang, alerts_db=alerts_db
        ).model_dump(mode="json"),
        "plan": None
        if plan is None
        else {
            "id": plan.id,
            "diagnosis": plan.diagnosis,
            "status": plan.status,
            "current_phase_number": plan.current_phase_number,
            "total_phases": plan.total_phases,
            "duration_weeks": plan.duration_weeks,
            "exercises": [
                {
                    "id": e.id,
                    "name": e.exercise_name,
                    "phase_number": e.phase_number,
                    "sets": e.sets,
                    "reps": e.reps,
                    "hold_seconds": e.hold_seconds,
                    "duration_minutes": e.duration_minutes,
                    "frequency": e.frequency,
                    "days_per_week": e.days_per_week,
                }
                for e in exercises
            ],
        },
        "labs": [LabResultOut.model_validate(row).model_dump(mode="json") for row in labs],
        "vitals": [_vital_payload(row) for row in vitals],
        "documents": [
            {
                "id": d.id,
                "kind": d.document_kind,
                "filename": d.original_filename,
                "created_at": d.created_at.isoformat() if d.created_at else None,
                "text": d.extracted_text,
            }
            for d in documents
        ],
    }


@router.get("/sessions/{session_id}/patient-record")
def get_mdt_patient_record(
    session_id: int,
    request: Request,
    lang: Optional[str] = Query(None, max_length=8),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    """The patient's full record for an MDT participant (spec 2026-09-24 §2). Web only:
    app/bootstrap/mobile_routes.py mounts an include-list that does not name it."""
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)
    reason, patient_clinic_id = _record_access(db, s, current_user)
    if reason:
        return {"available": False, "reason": reason}
    # Pinned to the patient's clinic: an outside participant's own RLS scope hides these rows.
    # Alerts are notifications, each visible under RLS only to its addressee: read them for
    # this patient outside recipient scoping, or every colleague sees "no alerts".
    with origin_clinic_read(patient_clinic_id, audit_context=f"mdt_session:{s.id}") as read_db, \
            trusted_patient_read(audit_context=f"mdt_session:{s.id}:alerts") as alerts_db:
        patient = read_db.get(Patient, s.patient_id)
        if patient is None or patient.clinic_id != patient_clinic_id:
            return {"available": False, "reason": "outside_access_not_approved"}
        record = _patient_record_payload(read_db, patient, doctor_id=current_user.id, lang=lang, alerts_db=alerts_db)
    record_phi_read(db, actor=current_user, patient_id=s.patient_id, resource="mdt_patient_record", request=request)
    return record


@router.post("/sessions/{session_id}/chat")
def send_mdt_chat(
    session_id: int,
    payload: ChatPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)

    msg = MdtCaseMessage(
        session_id=s.id, sender_id=current_user.id, message=payload.message.strip()
    )
    db.add(msg)
    db.flush()
    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="chat_message",
        details={"message_id": msg.id},
    )
    db.commit()
    db.refresh(msg)
    return {"id": msg.id, "created_at": msg.created_at.isoformat() if msg.created_at else None}


@router.post("/sessions/{session_id}/chat/upload")
async def upload_mdt_session_file(
    session_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    def _session_with_access():
        s = _session_by_id(db, session_id)
        if not s or not s.team_id:
            raise HTTPException(400, detail="Session must have team_id for file storage")
        _verify_mdt_session_access(db, s, current_user, clinic_id)
        return s

    s = await db_in_thread(_session_with_access)

    if not file.filename:
        raise HTTPException(400, detail="filename required")
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in CHAT_EXTS:
        raise HTTPException(400, detail="file type not allowed")
    raw = await file.read()
    if len(raw) > CHAT_MAX_BYTES:
        raise HTTPException(413, detail="file too large")
    safe = f"{uuid.uuid4().hex}.{ext}"
    try:
        team_dir = mdt_chat_dir(s.team_id)
    except StorageUnavailable as exc:
        raise HTTPException(503, detail="File storage is unavailable") from exc
    (team_dir / safe).write_bytes(raw)
    display = f"{file.filename}|{safe}|{len(raw)}"

    def _record() -> int:
        msg = MdtCaseMessage(session_id=s.id, sender_id=current_user.id, message=display)
        db.add(msg)
        db.flush()
        _audit(
            db,
            session_id=s.id,
            patient_id=s.patient_id,
            actor_id=current_user.id,
            event_type="file_upload",
            details={"filename": safe},
        )
        db.commit()
        return msg.id

    message_id = await db_in_thread(_record)
    return {"message_id": message_id, "stored_as": safe, "team_id": s.team_id}


@router.get("/sessions/{session_id}/decisions")
def list_session_decisions(
    session_id: int,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)
    rows = (
        db.query(MdtCaseDecision)
        .filter(MdtCaseDecision.session_id == session_id)
        .order_by(desc(MdtCaseDecision.created_at))
        .limit(100)
        .all()
    )
    out = []
    for d in rows:
        owner = (
            db.query(User).filter(User.id == d.owner_user_id).first() if d.owner_user_id else None
        )
        out.append(
            {
                "decision_id": d.id,
                "decision_type": d.decision_type,
                "summary": d.summary,
                "rationale": d.rationale,
                "owner_user_id": d.owner_user_id,
                "owner_name": owner.full_name if owner else None,
                "due_date": d.due_date.isoformat() if d.due_date else None,
                "linked_plan_id": d.linked_plan_id,
                "status": d.status,
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
        )
    return {"decisions": out}


def _session_decision(db: Session, session_id: int, decision_id: int) -> Optional[MdtCaseDecision]:
    return (
        db.query(MdtCaseDecision)
        .filter(MdtCaseDecision.id == decision_id, MdtCaseDecision.session_id == session_id)
        .first()
    )


@router.post("/sessions/{session_id}/decisions")
def save_decision(
    session_id: int,
    payload: DecisionPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)
    row = MdtCaseDecision(
        session_id=s.id,
        decision_type=payload.decision_type,
        summary=payload.summary,
        rationale=payload.rationale,
        owner_user_id=payload.owner_user_id,
        due_date=payload.due_date,
        linked_plan_id=payload.linked_plan_id,
        status="open",
    )
    db.add(row)
    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="decision_saved",
        details={"decision_type": payload.decision_type},
    )
    db.commit()
    db.refresh(row)
    return {"decision_id": row.id}


@router.get("/sessions/{session_id}/recommendations")
def list_session_recommendations(
    session_id: int,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)
    rows = (
        db.query(MdtCaseRecommendation)
        .filter(
            MdtCaseRecommendation.session_id == session_id, MdtCaseRecommendation.status == "active"
        )
        .order_by(desc(MdtCaseRecommendation.created_at))
        .limit(100)
        .all()
    )
    users = {
        u.id: u
        for u in db.query(User).filter(User.id.in_([r.author_user_id for r in rows] or [0])).all()
    }
    return {
        "recommendations": [
            {
                "recommendation_id": r.id,
                "author_user_id": r.author_user_id,
                "author_name": users.get(r.author_user_id).full_name
                if users.get(r.author_user_id)
                else None,
                "author_role": r.author_role,
                "specialty": public_specialty(r.specialty),
                "organization_label": r.organization_label,
                "assessment": r.assessment,
                "recommendation": r.recommendation,
                "rationale": r.rationale,
                "evidence": r.evidence_json or [],
                "contraindications": r.contraindications,
                "confidence": r.confidence,
                "rehab_plan_modification_suggested": r.rehab_plan_modification_suggested,
                "follow_up": r.follow_up,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.post("/sessions/{session_id}/recommendations")
def save_session_recommendation(
    session_id: int,
    payload: RecommendationPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)
    doctor = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()
    row = MdtCaseRecommendation(
        session_id=s.id,
        author_user_id=current_user.id,
        author_role=current_user.role,
        specialty=public_specialty(doctor.specialty if doctor else None),
        organization_label=clinic.name if clinic else None,
        assessment=payload.assessment.strip(),
        recommendation=payload.recommendation.strip(),
        rationale=payload.rationale.strip() if payload.rationale else None,
        evidence_json=payload.evidence or [],
        contraindications=payload.contraindications.strip() if payload.contraindications else None,
        confidence=payload.confidence,
        rehab_plan_modification_suggested=payload.rehab_plan_modification_suggested,
        follow_up=payload.follow_up.strip() if payload.follow_up else None,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="recommendation_saved",
        details={
            "recommendation_id": row.id,
            "rehab_plan_modification_suggested": row.rehab_plan_modification_suggested,
        },
    )
    db.commit()
    db.refresh(row)
    return {"recommendation_id": row.id, "status": row.status}


@router.post("/sessions/{session_id}/decisions/{decision_id}/stance")
def record_decision_stance(
    session_id: int,
    decision_id: int,
    payload: DecisionStancePayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)
    decision = _session_decision(db, session_id, decision_id)
    if not decision:
        raise HTTPException(404, detail="Decision not found")
    row = (
        db.query(MdtDecisionParticipant)
        .filter(
            MdtDecisionParticipant.decision_id == decision_id,
            MdtDecisionParticipant.user_id == current_user.id,
        )
        .first()
    )
    if row:
        row.stance = payload.stance
        row.comment = payload.comment
        row.recorded_at = datetime.now(timezone.utc)
    else:
        row = MdtDecisionParticipant(
            decision_id=decision_id,
            user_id=current_user.id,
            stance=payload.stance,
            comment=payload.comment,
        )
        db.add(row)
    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="decision_stance_recorded",
        details={"decision_id": decision_id, "stance": payload.stance},
    )
    db.commit()
    return {"decision_id": decision_id, "stance": payload.stance}


@router.post("/sessions/{session_id}/actions")
def create_action_item(
    session_id: int,
    payload: ActionItemPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)
    if payload.decision_id and not _session_decision(db, session_id, payload.decision_id):
        raise HTTPException(404, detail="Decision not found")
    row = MdtActionItem(
        session_id=s.id,
        decision_id=payload.decision_id,
        owner_user_id=payload.owner_user_id,
        action=payload.action.strip(),
        due_date=payload.due_date,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="action_item_created",
        details={"action_item_id": row.id, "owner_user_id": payload.owner_user_id},
    )
    db.commit()
    return {"action_item_id": row.id, "status": row.status}


@router.post("/sessions/{session_id}/plan-change-proposals")
def create_plan_change_proposal(
    session_id: int,
    payload: PlanChangeProposalPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)
    decision = _session_decision(db, session_id, payload.decision_id)
    if not decision:
        raise HTTPException(404, detail="Decision not found")
    if s.clinic_id != clinic_id:
        raise HTTPException(403, detail="Only the owning clinic may propose rehab plan changes")
    if payload.current_plan_id:
        plan = db.query(RehabPlan).filter(RehabPlan.id == payload.current_plan_id).first()
        if not plan or plan.patient_id != s.patient_id:
            raise HTTPException(422, detail="Current plan must belong to the MDT patient")
    row = MdtPlanChangeProposal(
        session_id=s.id,
        decision_id=decision.id,
        patient_id=s.patient_id,
        current_plan_id=payload.current_plan_id,
        proposed_by_user_id=current_user.id,
        impact_json=payload.impact,
        clinical_reason=payload.clinical_reason.strip(),
        status="pending_approval",
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="plan_change_proposal_created",
        details={"proposal_id": row.id, "decision_id": decision.id},
    )
    db.commit()
    return {"proposal_id": row.id, "status": row.status}


@router.get("/sessions/{session_id}/plan-change-proposals")
def list_plan_change_proposals(
    session_id: int,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, current_user, clinic_id)
    rows = (
        db.query(MdtPlanChangeProposal)
        .filter(MdtPlanChangeProposal.session_id == s.id)
        .order_by(desc(MdtPlanChangeProposal.created_at), desc(MdtPlanChangeProposal.id))
        .limit(100)
        .all()
    )
    users = {
        u.id: u
        for u in db.query(User)
        .filter(
            User.id.in_(
                [
                    uid
                    for row in rows
                    for uid in (
                        row.proposed_by_user_id,
                        row.approved_by_user_id,
                        row.rejected_by_user_id,
                    )
                    if uid
                ]
                or [0]
            )
        )
        .all()
    }
    return {
        "proposals": [
            {
                "proposal_id": row.id,
                "decision_id": row.decision_id,
                "patient_id": row.patient_id,
                "current_plan_id": row.current_plan_id,
                "proposed_by_user_id": row.proposed_by_user_id,
                "proposed_by_name": users.get(row.proposed_by_user_id).full_name
                if users.get(row.proposed_by_user_id)
                else None,
                "clinical_reason": row.clinical_reason,
                "impact": row.impact_json or {},
                "status": row.status,
                "approved_by_user_id": row.approved_by_user_id,
                "approved_by_name": users.get(row.approved_by_user_id).full_name
                if row.approved_by_user_id and users.get(row.approved_by_user_id)
                else None,
                "rejected_by_user_id": row.rejected_by_user_id,
                "rejected_by_name": users.get(row.rejected_by_user_id).full_name
                if row.rejected_by_user_id and users.get(row.rejected_by_user_id)
                else None,
                "resulting_plan_id": row.resulting_plan_id,
                "decided_at": row.decided_at.isoformat() if row.decided_at else None,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    }


def _plan_change_proposal_by_id(db: Session, proposal_id: int) -> Optional[MdtPlanChangeProposal]:
    return db.query(MdtPlanChangeProposal).filter(MdtPlanChangeProposal.id == proposal_id).first()


def _verify_plan_change_decider(
    db: Session,
    *,
    proposal: MdtPlanChangeProposal,
    user: User,
    clinic_id: int,
) -> MdtCaseConference:
    s = _session_by_id(db, proposal.session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    _verify_mdt_session_access(db, s, user, clinic_id)
    if s.clinic_id != clinic_id:
        raise HTTPException(403, detail="Only the owning clinic may decide MDT rehab plan changes")
    if user.id not in {s.requesting_doctor_id, s.owning_doctor_id}:
        raise HTTPException(
            403, detail="Only the responsible doctor may decide MDT rehab plan changes"
        )
    return s


def _current_plan_for_mdt_proposal(
    db: Session,
    *,
    proposal: MdtPlanChangeProposal,
    session: MdtCaseConference,
) -> RehabPlan:
    q = db.query(RehabPlan).filter(
        RehabPlan.patient_id == session.patient_id,
        RehabPlan.clinic_id == session.clinic_id,
    )
    if proposal.current_plan_id:
        plan = q.filter(RehabPlan.id == proposal.current_plan_id).first()
    else:
        plan = (
            q.filter(RehabPlan.is_current_version == True)
            .order_by(desc(RehabPlan.created_at), desc(RehabPlan.id))
            .first()
        )
    if not plan:
        raise HTTPException(404, detail="Current rehab plan not found")
    return plan


@router.post("/plan-change-proposals/{proposal_id}/approve")
def approve_plan_change_proposal(
    proposal_id: int,
    payload: PlanChangeApprovalPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    proposal = _plan_change_proposal_by_id(db, proposal_id)
    if not proposal:
        raise HTTPException(404, detail="Plan change proposal not found")
    session = _verify_plan_change_decider(
        db, proposal=proposal, user=current_user, clinic_id=clinic_id
    )
    if proposal.status != "pending_approval":
        raise HTTPException(409, detail="Plan change proposal has already been decided")

    # ONE PLAN-APPROVAL AUTHORITY (S4). This route wrote a new RehabPlan version
    # with status "approved", is_approved=True and approved_at=now: the current plan's
    # text plus a free-text amendment and the copied exercises, set straight to
    # APPROVED outside the state machine and outside every v2 gate (no generation, no
    # verification, no findings decision, no four-language gate). Introduced by
    # 49e60038 (2026-08-26, "Complete MDT plan proposal lifecycle"). The MDT's
    # agreement is recorded here; the changed plan itself is generated and approved
    # through /api/plans/jobs, the one approval authority. Nothing is written to
    # rehab_plans or plan_exercises.
    current_plan = _current_plan_for_mdt_proposal(db, proposal=proposal, session=session)
    now = datetime.now(timezone.utc)
    approval_note = (payload.approval_note or "").strip()

    proposal.status = "approved"
    proposal.approved_by_user_id = current_user.id
    proposal.resulting_plan_id = None
    proposal.decided_at = now
    _audit(
        db,
        session_id=session.id,
        patient_id=session.patient_id,
        actor_id=current_user.id,
        event_type="plan_change_proposal_approved",
        details={
            "proposal_id": proposal.id,
            "current_plan_id": current_plan.id,
            "approval_note": approval_note or None,
            "plan_change": "generate_and_approve_through_plan_jobs",
        },
    )
    db.commit()
    return {
        "proposal_id": proposal.id,
        "status": proposal.status,
        "resulting_plan_id": None,
        "current_plan_id": current_plan.id,
        "plan_change": "generate_and_approve_through_plan_jobs",
    }


@router.post("/plan-change-proposals/{proposal_id}/reject")
def reject_plan_change_proposal(
    proposal_id: int,
    payload: PlanChangeRejectPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    proposal = _plan_change_proposal_by_id(db, proposal_id)
    if not proposal:
        raise HTTPException(404, detail="Plan change proposal not found")
    session = _verify_plan_change_decider(
        db, proposal=proposal, user=current_user, clinic_id=clinic_id
    )
    if proposal.status != "pending_approval":
        raise HTTPException(409, detail="Plan change proposal has already been decided")
    proposal.status = "rejected"
    proposal.rejected_by_user_id = current_user.id
    proposal.decided_at = datetime.now(timezone.utc)
    _audit(
        db,
        session_id=session.id,
        patient_id=session.patient_id,
        actor_id=current_user.id,
        event_type="plan_change_proposal_rejected",
        details={
            "proposal_id": proposal.id,
            "decision_id": proposal.decision_id,
            "rejection_reason": payload.rejection_reason.strip(),
        },
    )
    db.commit()
    return {"proposal_id": proposal.id, "status": proposal.status}


@router.post("/sessions/{session_id}/close")
def close_mdt_session(
    session_id: int,
    payload: CloseSessionPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    s = _session_by_id(db, session_id)
    if not s:
        raise HTTPException(404, detail="Session not found")
    if s.clinic_id != clinic_id:
        raise HTTPException(404, detail="Session not found")
    if s.requesting_doctor_id != current_user.id:
        raise HTTPException(403, detail="Only requesting doctor may close")
    s.status = "completed"
    s.closed_at = datetime.now(timezone.utc)
    if s.mdt_meeting_id:
        m = db.query(MdtMeeting).filter(MdtMeeting.id == s.mdt_meeting_id).first()
        if m:
            m.status = "completed"
    _audit(
        db,
        session_id=s.id,
        patient_id=s.patient_id,
        actor_id=current_user.id,
        event_type="session_closed",
        details={"summary": payload.summary},
    )
    db.commit()
    return {"status": "completed"}


@router.get("/patients/search")
def search_mdt_patients(
    q: str = Query("", max_length=120),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    """RBAC: assigned patients for doctor in current clinic. (The system admin
    used to get every active patient of the clinic here; it is refused by
    require_verified_doctor now.)"""
    # The ONE definition of "actively treats", not a hand-copied partial.
    # This site previously filtered doctor + clinic + the PATIENT's
    # enrollment status and nothing about the ASSIGNMENT, so an `ended` or
    # `paused` assignment still matched -- a scope that claims to list
    # assigned patients answering with patients the caller no longer
    # treats. Caught by the runtime assignment guard on production
    # (unguarded=1 of 52227), not by a unit test.
    qry = (
        db.query(Patient)
        .join(DoctorPatient, DoctorPatient.patient_id == Patient.id)
        .filter(
            active_assignment_filter(doctor_id=current_user.id, clinic_id=clinic_id),
            Patient.enrollment_status == "active",
        )
    )
    rows = qry.order_by(Patient.id.desc()).limit(50).all()
    out = []
    for p in rows:
        label = _patient_safe_label(p)
        if q and q.lower() not in label.lower() and q not in str(p.id):
            continue
        out.append({"patient_id": p.id, "label": label, "clinic_id": p.clinic_id})
    return {"results": out}


@router.post("/access-requests")
def create_access_request(
    payload: AccessRequestPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    target_clinic = db.query(Clinic).filter(Clinic.id == payload.owning_clinic_id).first()
    if not target_clinic:
        raise HTTPException(404, detail="Target clinic not found")
    if payload.owning_clinic_id == clinic_id:
        raise HTTPException(
            400, detail="Use the standard case conference flow for patients in your clinic."
        )

    scope_norm = _normalize_requested_scope(payload.requested_scope)
    allowed_req = {"full_case", "limited_clinical_packet", "anonymized_second_opinion"}
    if scope_norm not in allowed_req:
        raise HTTPException(422, detail="Requested access scope is not supported.")

    owning_id = payload.owning_doctor_id
    if owning_id is None:
        sample_patient = (
            db.query(Patient)
            .filter(
                Patient.clinic_id == payload.owning_clinic_id, Patient.enrollment_status == "active"
            )
            .first()
        )
        if sample_patient:
            rel = (
                db.query(DoctorPatient)
                .filter(
                    active_assignment_filter(
                        patient_id=sample_patient.id, clinic_id=payload.owning_clinic_id
                    )
                )
                .first()
            )
            owning_id = rel.doctor_id if rel else None

    req = MdtCaseAccessRequest(
        patient_id=None,
        resolved_patient_id=None,
        remote_patient_identifier=payload.remote_patient_id.strip(),
        remote_clinic_label=payload.remote_clinic,
        region=payload.region,
        requesting_doctor_id=current_user.id,
        requesting_clinic_id=clinic_id,
        owning_doctor_id=owning_id,
        owning_clinic_id=payload.owning_clinic_id,
        requested_scope=scope_norm,
        reason=payload.reason.strip(),
        clinical_question=payload.clinical_question.strip(),
        requested_specialty=payload.requested_specialty,
        urgency=payload.urgency,
        proposed_start=payload.proposed_start,
        privacy_level=payload.privacy_level,
        status="pending",
    )
    db.add(req)
    db.flush()

    notification_status = "not_configured"
    if owning_id:
        _notify(
            db,
            Notification(
                user_id=owning_id,
                # The template key is what localizes this row. Without one,
                # `render()` falls back to the literals below, which is why
                # this notification read in English in all four languages,
                # uz-Cyrl included. The literals stay as the fallback so a row
                # written before this change still says something true.
                # `reference` is a PHI placeholder, so a locked screen shows
                # the private preview rather than an identifier that links
                # back to a person.
                template_key="mdt_access_request",
                template_params={"reference": req.remote_patient_identifier},
                title="Patient access request",
                body=f"A colleague requested access for remote patient id {req.remote_patient_identifier}.",
                notification_type="mdt_access_request",
                priority="high",
                reference_type="mdt_access_request",
                reference_id=req.id,
                status="pending",
            ),
            recipient_clinic_id=_recipient_clinic(db, owning_id, clinic_id),
        )
        notification_status = "queued"

    _audit(
        db,
        session_id=None,
        patient_id=None,
        actor_id=current_user.id,
        event_type="access_request_created",
        details={"request_id": req.id, "owning_clinic_id": payload.owning_clinic_id},
    )
    db.commit()
    db.refresh(req)
    return {
        "request_id": req.id,
        "status": req.status,
        "requested_scope": req.requested_scope,
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "message": "Access request submitted.",
        "notification_status": notification_status,
    }


@router.get("/access-requests/pending")
def pending_access_requests(
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    q = db.query(MdtCaseAccessRequest).filter(
        MdtCaseAccessRequest.status.in_(("pending", "clarification_requested"))
    )
    q = q.filter(
        or_(
            MdtCaseAccessRequest.owning_doctor_id == current_user.id,
            MdtCaseAccessRequest.owning_clinic_id == clinic_id,
            MdtCaseAccessRequest.requesting_doctor_id == current_user.id,
        )
    )
    rows = q.order_by(desc(MdtCaseAccessRequest.created_at)).limit(100).all()
    return {"requests": [_serialize_access(db, r) for r in rows]}


@router.post("/access-requests/{request_id}/approve")
def approve_access(
    request_id: int,
    payload: AccessApprovePayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    r = db.query(MdtCaseAccessRequest).filter(MdtCaseAccessRequest.id == request_id).first()
    if not r:
        raise HTTPException(404, detail="Not found")
    if r.owning_clinic_id != clinic_id:
        raise HTTPException(403, detail="Only owning clinic context may approve")
    approved_norm = _normalize_approved_scope(payload.approved_scope)
    allowed = {"full_case", "limited_clinical_packet", "anonymized_second_opinion"}
    if approved_norm not in allowed:
        raise HTTPException(422, detail="Approved scope is not supported.")

    if payload.resolved_patient_id:
        p = db.query(Patient).filter(Patient.id == payload.resolved_patient_id).first()
        if not p or p.clinic_id != r.owning_clinic_id:
            raise HTTPException(422, detail="Resolved patient must belong to the owning clinic.")
        r.resolved_patient_id = payload.resolved_patient_id
        r.patient_id = payload.resolved_patient_id

    r.status = "approved"
    r.approved_scope = approved_norm
    r.approved_until = payload.approved_until
    r.decided_at = datetime.now(timezone.utc)
    if payload.note:
        r.approval_note = payload.note.strip()

    evt = "approval_full" if approved_norm == "full_case" else "approval_limited"
    if approved_norm == "anonymized_second_opinion":
        evt = "approval_anonymized"
    _audit(
        db,
        session_id=None,
        patient_id=r.resolved_patient_id or r.patient_id,
        actor_id=current_user.id,
        event_type=evt,
        details={"request_id": request_id, "approved_scope": approved_norm},
    )
    db.commit()
    return {"status": "approved", "approved_scope": approved_norm, "notification_status": "queued"}


@router.post("/access-requests/{request_id}/reject")
def reject_access(
    request_id: int,
    payload: AccessRejectPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    r = db.query(MdtCaseAccessRequest).filter(MdtCaseAccessRequest.id == request_id).first()
    if not r:
        raise HTTPException(404, detail="Not found")
    if r.owning_clinic_id != clinic_id:
        raise HTTPException(403, detail="Only owning clinic context may reject")
    r.status = "rejected"
    r.rejection_reason = payload.rejection_reason
    r.decided_at = datetime.now(timezone.utc)
    _audit(
        db,
        session_id=None,
        patient_id=r.resolved_patient_id or r.patient_id,
        actor_id=current_user.id,
        event_type="access_rejected",
        details={"request_id": request_id},
    )
    db.commit()
    return {"status": "rejected", "notification_status": "not_configured"}


@router.post("/access-requests/{request_id}/clarify")
def request_access_clarification(
    request_id: int,
    payload: AccessClarificationPayload,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    r = db.query(MdtCaseAccessRequest).filter(MdtCaseAccessRequest.id == request_id).first()
    if not r:
        raise HTTPException(404, detail="Not found")
    if r.owning_clinic_id != clinic_id:
        raise HTTPException(403, detail="Only owning clinic context may request clarification")
    r.status = "clarification_requested"
    _audit(
        db,
        session_id=None,
        patient_id=r.resolved_patient_id or r.patient_id,
        actor_id=current_user.id,
        event_type="clarification_requested",
        details={"request_id": request_id, "message": payload.message[:500]},
    )
    db.commit()
    return {"status": r.status, "notification_status": "queued"}


@router.get("/access-requests/approved")
def list_my_approved_access_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
):
    """Approved cross-clinic access for the requesting doctor (schedule external conferences)."""
    rows = (
        db.query(MdtCaseAccessRequest)
        .filter(
            MdtCaseAccessRequest.requesting_doctor_id == current_user.id,
            MdtCaseAccessRequest.status == "approved",
        )
        .order_by(desc(MdtCaseAccessRequest.decided_at))
        .limit(50)
        .all()
    )
    return {"requests": [_serialize_access(db, r) for r in rows]}


@router.get("/eligible-doctors")
def search_eligible_mdt_doctors(
    specialty: Optional[str] = None,
    clinic_id_filter: Optional[int] = Query(None, alias="clinic_id"),
    search: Optional[str] = None,
    patient_id: Optional[int] = None,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user: User = Depends(require_verified_doctor()),
):
    """Eligible doctors — defaults to current clinic; optional clinic_id for admin."""
    target_clinic = clinic_id_filter or clinic_id
    if target_clinic != clinic_id:
        raise HTTPException(403, detail="Cannot query other clinics")

    clinic_row = db.query(Clinic).filter(Clinic.id == target_clinic).first()
    clinic_name = clinic_row.name if clinic_row else None

    q = (
        db.query(User, Doctor)
        .join(DoctorClinicMembership, DoctorClinicMembership.doctor_user_id == User.id)
        .outerjoin(Doctor, Doctor.user_id == User.id)
        .filter(
            User.role == "doctor",
            User.is_active == True,
            DoctorClinicMembership.clinic_id == target_clinic,
            DoctorClinicMembership.status == "active",
        )
    )
    rows = q.limit(500).all()
    out: List[Dict[str, Any]] = []
    for user, doctor in rows:
        spec = doctor.specialty if doctor else None
        if specialty and spec and specialty.lower() not in (spec or "").lower():
            continue
        name = user.full_name or ""
        if search and search.lower() not in name.lower():
            continue
        out.append(
            {
                "user_id": user.id,
                "full_name": user.full_name,
                "specialty": public_specialty(spec),
                "clinic_id": target_clinic,
                "clinic_name": clinic_name,
                "is_verified": bool(doctor.is_verified) if doctor else False,
            }
        )
        if len(out) >= limit:
            break
    # Outside doctors holding a current approval for THIS patient come first: they are
    # the ones a search of the clinic can never return. Only for a doctor treating the
    # patient, so a patient id cannot be used to learn who holds approvals.
    if patient_id is not None and _doctor_may_access_patient(db, current_user.id, patient_id, clinic_id):
        outside: List[Dict[str, Any]] = []
        for a in _current_approvals(db, patient_id=patient_id):
            if a.requesting_doctor_id in {d["user_id"] for d in outside}:
                continue
            user = db.get(User, a.requesting_doctor_id)
            doctor = db.query(Doctor).filter(Doctor.user_id == a.requesting_doctor_id).first()
            name = (user.full_name if user else None) or ""
            spec = doctor.specialty if doctor else None
            if specialty and spec and specialty.lower() not in spec.lower():
                continue
            if search and search.lower() not in name.lower():
                continue
            clinic = db.get(Clinic, a.requesting_clinic_id)
            outside.append(
                {
                    "user_id": a.requesting_doctor_id,
                    "full_name": user.full_name if user else None,
                    "specialty": public_specialty(spec),
                    "clinic_id": a.requesting_clinic_id,
                    "clinic_name": clinic.name if clinic else None,
                    "is_verified": bool(doctor.is_verified) if doctor else False,
                    "access_scope": _normalize_approved_scope(a.approved_scope or ""),
                }
            )
        listed = {d["user_id"] for d in outside}
        out = (outside + [d for d in out if d["user_id"] not in listed])[:limit]
    return {"doctors": out}
