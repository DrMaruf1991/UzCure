from __future__ import annotations

"""
MDT Collaboration API Endpoints
===============================
Multidisciplinary Team management and collaboration.
"""
import uuid
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    UploadFile,
    File,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session, joinedload, selectinload

logger = logging.getLogger(__name__)
from sqlalchemy import and_, desc, func

from app.core.storage import StorageUnavailable, mdt_chat_dir, upload_root

MDT_CHAT_MAX_FILE_MB = 10
MDT_CHAT_MAX_FILE_BYTES = MDT_CHAT_MAX_FILE_MB * 1024 * 1024
MDT_CHAT_EDIT_WINDOW_SECONDS = 24 * 60 * 60
MDT_CHAT_ALLOWED_EXTENSIONS = {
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
# Backend-side guard: avoid expensive full-list scans on each keystroke.
ELIGIBLE_DOCTOR_SEARCH_MIN_CHARS = 2

MEETING_TYPES = {"regular", "urgent", "discharge_planning", "case_review"}
MEETING_STATUSES = {"scheduled", "in_progress", "completed", "cancelled"}
MEETING_STATUS_TRANSITIONS = {
    "scheduled": {"scheduled", "in_progress", "cancelled"},
    "in_progress": {"in_progress", "completed", "cancelled"},
    "completed": {"completed"},
    "cancelled": {"cancelled"},
}
# How far into the future a caller may schedule a meeting. 365 days covers
# discharge-planning cases that get booked many months out while still
# catching obviously wrong client payloads (e.g., year 2999).
MEETING_MAX_FUTURE_DAYS = 30
# Valid planned length for a meeting. Shorter runs are almost always client
# bugs; longer runs don't round-trip well through calendar invites.
MEETING_MIN_DURATION_MIN = 5
MEETING_MAX_DURATION_MIN = 60
# Note + agenda lengths are bounded so a runaway client cannot blow up
# Postgres TEXT indices or the notification body field.
MEETING_AGENDA_MAX_LEN = 5000
NOTE_CONTENT_MAX_LEN = 10000
CHAT_CONTENT_MAX_LEN = 4000
TEAM_NAME_MAX_LEN = 200

from app.db.database import SessionLocal, get_db
from app.core.db_thread import db_in_fresh_session, db_in_thread
from app.api.deps import get_current_user, get_current_clinic_id
from app.api.deps.patient_access import assert_not_system_admin
from app.models.user import User
from app.models.doctor import Doctor
from app.models.patient import Patient
from app.services.zoom_video_sdk import generate_video_sdk_token
from app.models.mdt import (
    MDT_ROLES,
    MdtChatMessage,
    MdtChatMessageRead,
    MdtMeeting,
    MdtMember,
    MdtNote,
    MdtTeam,
)
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.doctor_clinic_membership import DoctorClinicMembership

# Valid MDT member role codes — kept in one place so POST validators and the
# /roles endpoint can't drift.
MDT_MEMBER_ROLE_CODES = {r["code"] for r in MDT_ROLES}
from app.core.messages import get_message, MessageKey
from app.api.deps.ws_auth import extract_ws_token
from app.core.websocket_auth import require_live_websocket_session, require_token_clinic

from app.schemas.responses import (
    StatusResponse,
    GenericEndpointResponse,
)
from app.services.doctor_specialty import public_specialty

router = APIRouter()


def _ensure_utc_datetime(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None:
        raise ValueError(f"{field_name} must include timezone information")
    return value.astimezone(timezone.utc)


def _to_utc(value: datetime) -> datetime:
    """Normalize datetime to timezone-aware UTC (naive values assumed UTC)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _is_valid_meeting_status_transition(current_status: str, new_status: str) -> bool:
    current = (current_status or "scheduled").lower()
    target = new_status.lower()
    allowed = MEETING_STATUS_TRANSITIONS.get(current, {current})
    return target in allowed


def _apply_status_transition(meeting: MdtMeeting, new_status: str) -> None:
    """Stamp started_at / ended_at in lockstep with the status transition.

    We stamp on the *transition*, not on the setter, so a repeated
    scheduled->scheduled (no-op) write does not overwrite prior timestamps.
    The caller is expected to have already validated the transition via
    ``_is_valid_meeting_status_transition``.
    """
    now = datetime.now(timezone.utc)
    current = (meeting.status or "scheduled").lower()
    target = (new_status or "").lower()
    if current == target:
        return
    if target == "in_progress" and meeting.started_at is None:
        meeting.started_at = now
    if target == "completed":
        # A well-behaved client moves scheduled -> in_progress -> completed,
        # but we don't want to lose audit data if the client skipped the
        # intermediate state — backfill started_at to now so the duration
        # calc degrades gracefully.
        if meeting.started_at is None:
            meeting.started_at = now
        if meeting.ended_at is None:
            meeting.ended_at = now
    meeting.status = target


def _auto_complete_meetings(db: Session, meetings: List[MdtMeeting]) -> None:
    """Automatically complete meetings if their scheduled duration has elapsed.

    This is called when meetings are fetched to ensure stale 'scheduled' or
    'in_progress' meetings do not hang around indefinitely.
    """
    if not meetings:
        return

    now = datetime.now(timezone.utc)
    updated = False
    for meeting in meetings:
        current_status = (meeting.status or "scheduled").lower()
        if current_status in ("scheduled", "in_progress"):
            if meeting.meeting_date:
                m_date = _ensure_utc_datetime(meeting.meeting_date, "meeting_date")
                # Add 20 minutes buffer since meetings can run long
                duration = (meeting.duration_minutes or 60) + 15
                end_time = m_date + timedelta(minutes=duration)
                if now >= end_time:
                    _apply_status_transition(meeting, "completed")
                    updated = True
    if updated:
        db.commit()


def _resolve_patient_user_id(db: Session, team: MdtTeam) -> Optional[int]:
    patient = db.query(Patient).filter(Patient.id == team.patient_id).first()
    if patient and patient.user_id:
        return int(patient.user_id)
    return None


def _validate_invite_user_ids(
    db: Session,
    team: MdtTeam,
    clinic_id: int,
    user_ids: List[int],
) -> List[int]:
    """Resolve + validate invited user ids against clinic + team membership.

    Rules:
      - Each id must be a real user, active.
      - Doctors must have an active DoctorClinicMembership in the caller's
        clinic. A doctor from another clinic cannot be silently invited.
      - A patient user_id is allowed only if they are this team's patient.
      - External guests are not addressable via invite_user_ids (no user row);
        they show up via MdtMember rows instead.
      - Duplicates already removed upstream by the Pydantic validator.
    """
    if not user_ids:
        return []
    team_patient_user_id = _resolve_patient_user_id(db, team)
    valid: List[int] = []
    for uid in user_ids:
        user = db.query(User).filter(User.id == uid).first()
        if not user or not user.is_active:
            raise HTTPException(
                status_code=400,
                detail=f"invite_user_ids contains unknown or inactive user: {uid}",
            )
        if user.role == "patient":
            if team_patient_user_id != uid:
                raise HTTPException(
                    status_code=400,
                    detail="Patient invitees must match this team's patient",
                )
        else:
            if user.role == "doctor":
                active = (
                    db.query(DoctorClinicMembership)
                    .filter(
                        DoctorClinicMembership.doctor_user_id == uid,
                        DoctorClinicMembership.clinic_id == clinic_id,
                        DoctorClinicMembership.status == "active",
                    )
                    .first()
                )
                if not active:
                    raise HTTPException(
                        status_code=403,
                        detail=f"Doctor {uid} is not active in this clinic",
                    )

            # Require the user to be an active member of this MDT team
            is_member = (
                db.query(MdtMember)
                .filter(
                    MdtMember.team_id == team.id,
                    MdtMember.user_id == uid,
                    MdtMember.is_active == True,
                )
                .first()
            )
            if not is_member:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invited user {uid} is not an active member of this MDT team",
                )
        valid.append(uid)
    return valid


def _format_meeting_notification(meeting: MdtMeeting, *, action: str) -> tuple[str, str, str]:
    """Return (title, body, priority) for a meeting notification.

    Kept small and deterministic so tests can assert on the exact strings.
    """
    iso = meeting.meeting_date.isoformat() if meeting.meeting_date else ""
    type_label = (meeting.meeting_type or "regular").replace("_", " ").title()
    if action == "invited":
        return (
            f"MDT meeting invite: {type_label}",
            f"You are invited to an MDT meeting scheduled for {iso}.",
            "high" if meeting.meeting_type == "urgent" else "normal",
        )
    if action == "rescheduled":
        return (
            f"MDT meeting rescheduled: {type_label}",
            f"The MDT meeting has been moved to {iso}.",
            "normal",
        )
    if action == "cancelled":
        return (
            f"MDT meeting cancelled: {type_label}",
            "The MDT meeting has been cancelled.",
            "normal",
        )
    return (
        f"MDT meeting update: {type_label}",
        f"An MDT meeting is scheduled for {iso}.",
        "normal",
    )


# Caller-side action vocabulary maps to the `action` param of the
# consolidated `mdt_meeting_change` event. Router + template both share
# one event_type; the param distinguishes create vs reschedule vs cancel.
_MDT_ACTION_PARAM: dict[str, str] = {
    "invited": "created",
    "created": "created",
    "rescheduled": "updated",
    "updated": "updated",
    "cancelled": "cancelled",
}


def _dispatch_meeting_notifications(
    db: Session,
    meeting: MdtMeeting,
    team: MdtTeam,
    *,
    action: str,
    user_ids: List[int],
    actor_id: int,
) -> int:
    """Route a meeting event through the tier notification router.

    Each target user receives a tier-2 notification via the unified router
    so push + coalesce + prefs all apply. Caller still owns the surrounding
    transaction; the router commits its own writes internally per dispatch.
    """
    if not user_ids:
        return 0
    from app.services.notification_router import notify  # local to avoid cycles

    action_param = _MDT_ACTION_PARAM.get(action, "updated")
    team_name = getattr(getattr(meeting, "team", None), "name", "") or ""
    meeting_time = (
        meeting.meeting_date.isoformat() if getattr(meeting, "meeting_date", None) else ""
    )

    staged = 0
    for uid in user_ids:
        if uid == actor_id:
            continue
        notify(
            db,
            "mdt_meeting_change",
            doctor_user_id=uid,
            template_key="mdt_meeting_change",
            template_params={
                "team_name": team_name,
                "action": action_param,
                "meeting_time": meeting_time,
            },
            reference_type="mdt_meeting",
            reference_id=meeting.id,
            dedup_ref_key=f"meeting:{meeting.id}:{action}",
        )
        staged += 1
    return staged


def _meeting_notification_targets(
    db: Session,
    team: MdtTeam,
    meeting: MdtMeeting,
    *,
    notify_patient: bool,
) -> List[int]:
    """Resolve the final list of user_ids to notify for a meeting event.

    MDT is a physician-only collaboration surface; patients never appear
    in the MDT inbox. The ``notify_patient`` flag is kept for caller
    compatibility but ignored — patient user_ids are always stripped.
    """
    ids: List[int] = list(meeting.invited_user_ids or [])
    # Explicit guard: drop the team's patient user_id even if a stale
    # caller still passes notify_patient=True. Keeps MDT scoped to clinicians.
    patient_user_id = _resolve_patient_user_id(db, team)
    seen: set[int] = set()
    unique: List[int] = []
    for uid in ids:
        if uid in seen or uid == patient_user_id:
            continue
        seen.add(uid)
        unique.append(uid)
    return unique


class MdtChatConnectionManager:
    """Manages WebSocket connections per MDT team."""

    def __init__(self):
        # {team_id: {user_id: websocket}}
        self.active_connections: Dict[int, Dict[int, WebSocket]] = {}
        self._socket_auth: Dict[WebSocket, tuple[str, int]] = {}

    async def connect(
        self,
        websocket: WebSocket,
        team_id: int,
        user_id: int,
        token: str,
        clinic_id: int,
        subprotocol: Optional[str] = None,
    ):
        await websocket.accept(subprotocol=subprotocol)
        if team_id not in self.active_connections:
            self.active_connections[team_id] = {}
        previous = self.active_connections[team_id].get(user_id)
        self.active_connections[team_id][user_id] = websocket
        self._socket_auth[websocket] = (token, clinic_id)
        if previous is not None and previous is not websocket:
            self._socket_auth.pop(previous, None)
            try:
                await previous.close(code=1000, reason="Connection replaced")
            except Exception:
                logger.warning(
                    "Failed to close replaced MDT socket team=%s user=%s",
                    team_id,
                    user_id,
                    exc_info=True,
                )

    def disconnect(self, team_id: int, user_id: int, websocket: Optional[WebSocket] = None) -> bool:
        if team_id in self.active_connections:
            current = self.active_connections[team_id].get(user_id)
            if current is None or (websocket is not None and current is not websocket):
                return False
            self.active_connections[team_id].pop(user_id, None)
            self._socket_auth.pop(current, None)
            if not self.active_connections[team_id]:
                del self.active_connections[team_id]
            return True
        return False

    def _socket_authorized(self, team_id: int, user_id: int, websocket: WebSocket) -> bool:
        auth = self._socket_auth.get(websocket)
        if auth is None:
            return False
        token, clinic_id = auth
        db = SessionLocal()
        try:
            payload, user = require_live_websocket_session(db, token)
            require_token_clinic(payload, clinic_id)
            if user.id != user_id or _get_team_clinic_id(db, team_id) != clinic_id:
                return False
            _verify_mdt_access(db, team_id, user, clinic_id)
            return True
        except HTTPException:
            return False
        except Exception:
            logger.exception("MDT recipient authorization failed team=%s user=%s", team_id, user_id)
            return False
        finally:
            db.close()

    async def broadcast(self, team_id: int, payload: dict, exclude_user_id: Optional[int] = None):
        if team_id not in self.active_connections:
            return
        for connected_user_id, websocket in list(self.active_connections[team_id].items()):
            if exclude_user_id is not None and connected_user_id == exclude_user_id:
                continue
            # Re-authorizing a recipient queries the database: keep it off the loop.
            if not await db_in_thread(
                lambda: self._socket_authorized(team_id, connected_user_id, websocket)
            ):
                try:
                    await websocket.close(code=4403, reason="Authorization expired")
                finally:
                    self.disconnect(team_id, connected_user_id, websocket)
                continue
            try:
                await websocket.send_json(payload)
            except Exception:
                self.disconnect(team_id, connected_user_id, websocket)


chat_manager = MdtChatConnectionManager()


def _verify_mdt_access(db: Session, team_id: int, current_user: User, clinic_id: int):
    """Verify user can access this MDT team.

    Rules:
      * The system admin is refused: MDT content is clinical.
      * Patient role is denied (MDT is doctor-only collaboration).
      * Doctor must be team lead OR active team member AND team's
        clinic_id must match the current clinic context.
    """
    assert_not_system_admin(current_user)

    if current_user.role == "patient":
        raise HTTPException(
            status_code=403,
            detail="MDT discussions are doctor-only",
        )

    team = (
        db.query(MdtTeam)
        .filter(
            MdtTeam.id == team_id,
            MdtTeam.clinic_id == clinic_id,
        )
        .first()
    )
    if not team:
        raise HTTPException(
            status_code=403,
            detail="Access denied: team outside current clinic",
        )

    if team.lead_doctor_id == current_user.id:
        return

    member = (
        db.query(MdtMember)
        .filter(
            MdtMember.team_id == team_id,
            MdtMember.user_id == current_user.id,
            MdtMember.is_active == True,
        )
        .first()
    )
    if member:
        return

    raise HTTPException(
        status_code=403,
        detail="Access denied: not a member of this MDT team",
    )


def _get_user_from_token(token: str, db: Session) -> Optional[User]:
    try:
        _, user = require_live_websocket_session(db, token)
        return user
    except HTTPException:
        return None


def _get_team_clinic_id(db: Session, team_id: int) -> int:
    team = db.query(MdtTeam).filter(MdtTeam.id == team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_TEAM_NOT_FOUND))
    return int(team.clinic_id)


def _build_chat_message_response(
    db: Session, message: MdtChatMessage, current_user_id: int
) -> MdtChatMessageResponse:
    sender = db.query(User).filter(User.id == message.sender_id).first()
    reply_preview: Optional[MdtChatReplyPreview] = None

    if message.reply_to_message_id:
        reply_msg = (
            db.query(MdtChatMessage)
            .filter(MdtChatMessage.id == message.reply_to_message_id)
            .first()
        )
        if reply_msg and not reply_msg.is_deleted:
            reply_sender = db.query(User).filter(User.id == reply_msg.sender_id).first()
            reply_preview = MdtChatReplyPreview(
                id=reply_msg.id,
                sender_id=reply_msg.sender_id,
                sender_name=reply_sender.full_name if reply_sender else None,
                content=reply_msg.content,
                created_at=reply_msg.created_at,
            )

    read_receipt = (
        db.query(MdtChatMessageRead)
        .filter(
            MdtChatMessageRead.message_id == message.id,
            MdtChatMessageRead.user_id == current_user_id,
        )
        .first()
    )

    attachment = None
    display_content = message.content
    if message.message_type in ("file", "image"):
        attachment = _decode_mdt_attachment(message.content, message.team_id)
        if attachment is not None:
            # Don't leak the encoded "name|safe|size" blob to the client.
            display_content = ""

    return MdtChatMessageResponse(
        id=message.id,
        team_id=message.team_id,
        sender_id=message.sender_id,
        sender_name=sender.full_name if sender else None,
        message_type=message.message_type,
        content=display_content,
        reply_to_message_id=message.reply_to_message_id,
        reply_to=reply_preview,
        created_at=message.created_at,
        edited_at=message.edited_at,
        is_edited=message.edited_at is not None,
        is_mine=message.sender_id == current_user_id,
        is_read=read_receipt is not None,
        attachment=attachment,
    )


# ============ SCHEMAS ============


class MdtMemberCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    role: str
    specialty: Optional[str] = Field(default=None, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=50)
    user_id: Optional[int] = Field(default=None, ge=1)
    is_external: bool = False
    external_organization: Optional[str] = Field(default=None, max_length=200)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("name is required")
        return cleaned

    @field_validator("role")
    @classmethod
    def _validate_role(cls, value: str) -> str:
        normalized = (value or "").strip().lower()
        if normalized not in MDT_MEMBER_ROLE_CODES:
            raise ValueError(f"role must be one of: {', '.join(sorted(MDT_MEMBER_ROLE_CODES))}")
        return normalized


class EligibleDoctorResponse(BaseModel):
    user_id: int
    full_name: Optional[str]
    specialty: Optional[str]
    is_verified: bool

    model_config = ConfigDict(from_attributes=True)


class MdtMemberResponse(BaseModel):
    id: int
    name: str
    role: str
    specialty: Optional[str]
    phone: Optional[str]
    is_external: bool
    external_organization: Optional[str]
    is_active: bool
    joined_at: datetime

    model_config = ConfigDict(from_attributes=True)


class MdtTeamCreate(BaseModel):
    patient_id: int = Field(..., ge=1)
    team_name: Optional[str] = Field(default=None, max_length=TEAM_NAME_MAX_LEN)

    @field_validator("team_name")
    @classmethod
    def _strip_team_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class MdtTeamResponse(BaseModel):
    id: int
    clinic_id: int
    patient_id: int
    team_name: Optional[str]
    lead_doctor_id: int
    is_active: bool
    created_at: datetime
    members: List[MdtMemberResponse] = []

    model_config = ConfigDict(from_attributes=True)

    @field_validator("members", mode="before")
    @classmethod
    def filter_active_members(cls, v):
        """Only return active members in the response."""
        if v is None:
            return []
        return [m for m in v if getattr(m, "is_active", True)]


class MdtMeetingCreate(BaseModel):
    team_id: int = Field(..., ge=1)
    meeting_date: datetime
    meeting_type: str = "regular"
    agenda: Optional[str] = Field(default=None, max_length=MEETING_AGENDA_MAX_LEN)
    duration_minutes: Optional[int] = Field(
        default=None,
        ge=MEETING_MIN_DURATION_MIN,
        le=MEETING_MAX_DURATION_MIN,
    )
    # Internal user ids to invite. Duplicates removed server-side. Non-team,
    # cross-clinic, or inactive users are rejected by the endpoint handler.
    invite_user_ids: List[int] = Field(default_factory=list)
    # If true (default), the patient's own user account also receives a
    # Notification — the MDT meeting is about their care, they should see it.
    notify_patient: bool = True

    @field_validator("meeting_date")
    @classmethod
    def validate_meeting_date(cls, value: datetime) -> datetime:
        meeting_date = _ensure_utc_datetime(value, "meeting_date")
        now = datetime.now(timezone.utc)
        if meeting_date <= now:
            raise ValueError("meeting_date must be in the future")
        if meeting_date > now + timedelta(days=MEETING_MAX_FUTURE_DAYS):
            raise ValueError(f"meeting_date must be within {MEETING_MAX_FUTURE_DAYS} days from now")
        return meeting_date

    @field_validator("meeting_type")
    @classmethod
    def validate_meeting_type(cls, value: str) -> str:
        meeting_type = value.strip().lower()
        if meeting_type not in MEETING_TYPES:
            raise ValueError(f"meeting_type must be one of: {', '.join(sorted(MEETING_TYPES))}")
        return meeting_type

    @field_validator("agenda")
    @classmethod
    def _strip_agenda(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("invite_user_ids")
    @classmethod
    def _dedupe_invite_user_ids(cls, value: List[int]) -> List[int]:
        seen: set[int] = set()
        out: List[int] = []
        for uid in value or []:
            if not isinstance(uid, int) or uid < 1:
                raise ValueError("invite_user_ids must be positive integers")
            if uid in seen:
                continue
            seen.add(uid)
            out.append(uid)
        return out


class MdtMeetingUpdate(BaseModel):
    status: Optional[str] = None
    meeting_type: Optional[str] = None
    # Reschedule support: clients can move the meeting to a new future slot.
    # Omitted by default so status-only updates don't accidentally clear it.
    meeting_date: Optional[datetime] = None
    duration_minutes: Optional[int] = Field(
        default=None,
        ge=MEETING_MIN_DURATION_MIN,
        le=MEETING_MAX_DURATION_MIN,
    )
    agenda: Optional[str] = Field(default=None, max_length=MEETING_AGENDA_MAX_LEN)
    discussion_notes: Optional[str] = None
    decisions: Optional[List[str]] = None
    action_items: Optional[List[dict]] = None
    attendees: Optional[List[int]] = None
    follow_up_date: Optional[datetime] = None
    follow_up_notes: Optional[str] = None

    @field_validator("status")
    @classmethod
    def validate_status(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        normalized = value.strip().lower()
        if normalized not in MEETING_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(sorted(MEETING_STATUSES))}")
        return normalized

    @field_validator("meeting_type")
    @classmethod
    def _validate_meeting_type(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        normalized = value.strip().lower()
        if normalized not in MEETING_TYPES:
            raise ValueError(f"meeting_type must be one of: {', '.join(sorted(MEETING_TYPES))}")
        return normalized

    @field_validator("meeting_date")
    @classmethod
    def _validate_meeting_date(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return None
        normalized = _ensure_utc_datetime(value, "meeting_date")
        now = datetime.now(timezone.utc)
        if normalized <= now:
            raise ValueError("meeting_date must be in the future")
        if normalized > now + timedelta(days=MEETING_MAX_FUTURE_DAYS):
            raise ValueError(f"meeting_date must be within {MEETING_MAX_FUTURE_DAYS} days from now")
        return normalized

    @field_validator("follow_up_date")
    @classmethod
    def validate_follow_up_date(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return value
        return _ensure_utc_datetime(value, "follow_up_date")


class MeetingRecordingUpdate(BaseModel):
    is_recorded: bool
    recording_url: Optional[str] = None


class VideoSdkPayload(BaseModel):
    token: str
    session_name: str


class VideoPermissionPayload(BaseModel):
    can_use_microphone: bool
    can_use_camera: bool
    can_share_screen: bool
    can_record: bool


def _build_mdt_zoom_permissions(*, is_host: bool) -> dict[str, bool]:
    """Return frontend-facing media permissions for MDT Zoom sessions."""
    return {
        "can_use_microphone": True,
        "can_use_camera": True,
        "can_share_screen": True,
        "can_record": is_host,
    }


class MdtMeetingJoinResponse(BaseModel):
    status: str
    meeting_id: int
    video_sdk: VideoSdkPayload
    permissions: VideoPermissionPayload


class MdtMeetingResponse(BaseModel):
    id: int
    team_id: int
    meeting_date: datetime
    meeting_type: str
    status: str
    agenda: Optional[str]
    duration_minutes: Optional[int] = None
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    discussion_notes: Optional[str]
    decisions: Optional[List[str]]
    action_items: Optional[List[dict]]
    attendees: Optional[List[int]]
    invited_user_ids: Optional[List[int]] = None
    is_recorded: bool = False
    recording_url: Optional[str] = None
    follow_up_date: Optional[datetime]
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


MDT_NOTE_TYPES = {"general", "assessment", "follow_up", "urgent"}


class MdtNoteCreate(BaseModel):
    team_id: int = Field(..., ge=1)
    meeting_id: Optional[int] = Field(default=None, ge=1)
    note_type: str = "general"
    content: str = Field(..., min_length=1, max_length=NOTE_CONTENT_MAX_LEN)
    is_urgent: bool = False
    requires_response: bool = False

    @field_validator("note_type")
    @classmethod
    def _validate_note_type(cls, value: str) -> str:
        normalized = (value or "").strip().lower()
        if normalized not in MDT_NOTE_TYPES:
            raise ValueError(f"note_type must be one of: {', '.join(sorted(MDT_NOTE_TYPES))}")
        return normalized

    @field_validator("content")
    @classmethod
    def _strip_content(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("content is required")
        return cleaned


class MdtNoteResponse(BaseModel):
    id: int
    team_id: int
    meeting_id: Optional[int]
    author_id: int
    author_role: Optional[str]
    note_type: str
    content: str
    is_urgent: bool
    requires_response: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class MdtTeamUpdate(BaseModel):
    team_name: Optional[str] = Field(default=None, max_length=TEAM_NAME_MAX_LEN)
    lead_doctor_id: Optional[int] = None
    is_active: Optional[bool] = None

    @field_validator("team_name")
    @classmethod
    def _strip_team_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("team_name cannot be empty")
        return cleaned


class MdtMemberUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    role: Optional[str] = None
    specialty: Optional[str] = Field(default=None, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=50)
    is_external: Optional[bool] = None
    external_organization: Optional[str] = Field(default=None, max_length=200)
    is_active: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name cannot be empty")
        return cleaned


class MdtNoteUpdate(BaseModel):
    note_type: Optional[str] = None
    content: Optional[str] = Field(default=None, min_length=1, max_length=NOTE_CONTENT_MAX_LEN)
    is_urgent: Optional[bool] = None
    requires_response: Optional[bool] = None

    @field_validator("content")
    @classmethod
    def _strip_content(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("content cannot be empty")
        return cleaned


MDT_CHAT_MESSAGE_TYPES = {"text", "image", "file", "system"}


class MdtChatMessageCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=CHAT_CONTENT_MAX_LEN)
    message_type: str = "text"
    reply_to_message_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("content")
    @classmethod
    def _strip_content(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("content is required")
        return cleaned

    @field_validator("message_type")
    @classmethod
    def _validate_message_type(cls, value: str) -> str:
        normalized = (value or "text").strip().lower()
        if normalized not in MDT_CHAT_MESSAGE_TYPES:
            raise ValueError(
                f"message_type must be one of: {', '.join(sorted(MDT_CHAT_MESSAGE_TYPES))}"
            )
        return normalized


class MdtChatMessageReadRequest(BaseModel):
    message_ids: List[int] = Field(default_factory=list)


class MdtChatReplyPreview(BaseModel):
    id: int
    sender_id: int
    sender_name: Optional[str]
    content: str
    created_at: datetime


class MdtChatMessageUpdate(BaseModel):
    content: str


class MdtChatAttachmentInfo(BaseModel):
    name: str
    url: str
    size: int
    mime: str


class MdtChatMessageResponse(BaseModel):
    id: int
    team_id: int
    sender_id: int
    sender_name: Optional[str]
    message_type: str
    content: str
    reply_to_message_id: Optional[int]
    reply_to: Optional[MdtChatReplyPreview] = None
    created_at: datetime
    edited_at: Optional[datetime] = None
    is_edited: bool = False
    is_mine: bool
    is_read: bool
    attachment: Optional[MdtChatAttachmentInfo] = None


_MDT_MIME_BY_EXT = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
}


def _decode_mdt_attachment(content: str, team_id: int) -> Optional[MdtChatAttachmentInfo]:
    """Decode an attachment message's content ("name|safe|size") into a payload
    with a base-relative download URL. Returns None on malformed input."""
    parts = content.split("|")
    if len(parts) != 3:
        return None
    name, safe, size = parts
    ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else ""
    try:
        size_int = int(size)
    except ValueError:
        size_int = 0
    return MdtChatAttachmentInfo(
        name=name,
        url=f"/mdt/teams/{team_id}/chat/files/{safe}",
        size=size_int,
        mime=_MDT_MIME_BY_EXT.get(ext, "application/octet-stream"),
    )


class MdtChatUnreadCountResponse(BaseModel):
    unread_count: int


# ============ ENDPOINTS ============


@router.get("/roles", response_model=List[dict])
def get_mdt_roles() -> List[dict]:
    """Get available MDT roles."""
    return MDT_ROLES


@router.post("/teams", response_model=MdtTeamResponse)
def create_mdt_team(
    data: MdtTeamCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Create a doctor-led MDT around a specific patient.

    Tenancy: MDT belongs to the lead doctor's CURRENT clinic, regardless of
    the patient's primary enrollment clinic. Doctor must have an active
    DoctorPatient relationship with the chosen patient in the current clinic.
    Multiple parallel teams per patient are allowed (e.g. ortho + neuro).
    """
    if current_user.role != "doctor":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_CREATE_MDT)
        )

    patient = (
        db.query(Patient)
        .options(joinedload(Patient.user))
        .filter(Patient.id == data.patient_id)
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    # Doctor must have an active DoctorPatient relationship in current clinic.
    # (The system admin no longer convenes MDTs; it is refused above.)
    rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=current_user.id, patient_id=data.patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    if not rel:
        raise HTTPException(
            status_code=403,
            detail="You can only convene MDT for patients in your active caseload at this clinic",
        )

    team = MdtTeam(
        clinic_id=clinic_id,
        patient_id=data.patient_id,
        team_name=data.team_name
        or f"MDT Team - {(patient.user.full_name if patient.user else None) or f'Patient #{patient.id}'}",
        lead_doctor_id=current_user.id,
    )
    db.add(team)
    db.commit()
    db.refresh(team)

    # Add lead doctor as first member
    lead_member = MdtMember(
        team_id=team.id,
        user_id=current_user.id,
        name=current_user.full_name or "Lead Doctor",
        role="physician",
        specialty="Lead Physician",
    )
    db.add(lead_member)
    db.commit()

    return team


@router.get("/teams", response_model=List[MdtTeamResponse])
def list_mdt_teams(
    patient_id: Optional[int] = None,
    is_active: Optional[bool] = True,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """List MDT teams in current clinic (doctor: only own/member; admin refused)."""
    assert_not_system_admin(current_user)
    if current_user.role == "patient":
        raise HTTPException(
            status_code=403,
            detail="MDT discussions are doctor-only",
        )

    query = (
        db.query(MdtTeam)
        .options(selectinload(MdtTeam.members))
        .filter(MdtTeam.clinic_id == clinic_id)
    )
    if patient_id is not None:
        query = query.filter(MdtTeam.patient_id == patient_id)
    if is_active is not None:
        query = query.filter(MdtTeam.is_active == is_active)

    query = query.outerjoin(
        MdtMember,
        and_(MdtMember.team_id == MdtTeam.id, MdtMember.is_active == True),
    ).filter((MdtMember.user_id == current_user.id) | (MdtTeam.lead_doctor_id == current_user.id))

    return query.distinct().order_by(desc(MdtTeam.created_at)).offset(skip).limit(limit).all()


@router.get("/teams/my", response_model=List[MdtTeamResponse])
def get_my_mdt_teams(
    is_active: Optional[bool] = True,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Doctor's MDT teams in current clinic (lead OR active member)."""
    if current_user.role == "patient":
        raise HTTPException(
            status_code=403,
            detail="MDT discussions are doctor-only",
        )

    query = (
        db.query(MdtTeam)
        .options(selectinload(MdtTeam.members))
        .outerjoin(
            MdtMember,
            and_(MdtMember.team_id == MdtTeam.id, MdtMember.is_active == True),
        )
        .filter(
            MdtTeam.clinic_id == clinic_id,
            (MdtMember.user_id == current_user.id) | (MdtTeam.lead_doctor_id == current_user.id),
        )
    )
    if is_active is not None:
        query = query.filter(MdtTeam.is_active == is_active)

    return query.distinct().order_by(desc(MdtTeam.created_at)).offset(skip).limit(limit).all()


@router.get("/teams/patient/{patient_id}", response_model=Optional[MdtTeamResponse])
def get_patient_mdt_team(
    patient_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get the patient's active MDT team (clinic-scoped). Returns null when the
    patient has no team — a normal case, not an error."""
    team = (
        db.query(MdtTeam)
        .options(selectinload(MdtTeam.members))
        .filter(
            MdtTeam.patient_id == patient_id,
            MdtTeam.clinic_id == clinic_id,
            MdtTeam.is_active == True,
        )
        .first()
    )

    if not team:
        return None
    _verify_mdt_access(db, team.id, current_user, clinic_id)
    return team


@router.get("/teams/{team_id}", response_model=MdtTeamResponse)
def get_mdt_team_by_id(
    team_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get MDT team by id."""
    team = (
        db.query(MdtTeam)
        .join(Patient, Patient.id == MdtTeam.patient_id)
        .filter(MdtTeam.id == team_id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not team:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_NOT_FOUND))
    _verify_mdt_access(db, team.id, current_user, clinic_id)
    return team


@router.patch("/teams/{team_id}", response_model=MdtTeamResponse)
def update_mdt_team(
    team_id: int,
    data: MdtTeamUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update MDT team metadata."""
    team = db.query(MdtTeam).filter(MdtTeam.id == team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_NOT_FOUND))
    _verify_mdt_access(db, team_id, current_user, clinic_id)

    if data.team_name is not None:
        team.team_name = data.team_name.strip() or team.team_name

    if data.lead_doctor_id is not None:
        doctor_user = (
            db.query(User).filter(User.id == data.lead_doctor_id, User.role == "doctor").first()
        )
        if not doctor_user:
            raise HTTPException(status_code=404, detail="Lead doctor not found")
        active_membership = (
            db.query(DoctorClinicMembership)
            .filter(
                DoctorClinicMembership.doctor_user_id == data.lead_doctor_id,
                DoctorClinicMembership.clinic_id == clinic_id,
                DoctorClinicMembership.status == "active",
            )
            .first()
        )
        if not active_membership:
            raise HTTPException(status_code=403, detail="Lead doctor is not active in this clinic")
        team.lead_doctor_id = data.lead_doctor_id

    if data.is_active is not None:
        team.is_active = data.is_active

    db.commit()
    db.refresh(team)
    return team


@router.delete("/teams/{team_id}", response_model=StatusResponse)
def archive_mdt_team(
    team_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Archive MDT team (soft delete)."""
    team = db.query(MdtTeam).filter(MdtTeam.id == team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_NOT_FOUND))
    _verify_mdt_access(db, team_id, current_user, clinic_id)

    if team.lead_doctor_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only lead doctor or admin can archive team")

    team.is_active = False
    db.query(MdtMember).filter(MdtMember.team_id == team_id).update({"is_active": False})
    db.commit()
    return {"status": "success", "message": "Team archived"}


@router.post("/teams/{team_id}/members", response_model=MdtMemberResponse)
def add_team_member(
    team_id: int,
    data: MdtMemberCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Add a member to MDT team."""
    team = db.query(MdtTeam).filter(MdtTeam.id == team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_TEAM_NOT_FOUND))
    _verify_mdt_access(db, team_id, current_user, clinic_id)

    # External members removed per product spec: MDT is an in-clinic doctor
    # collaboration, so every member must be a linked clinic doctor.
    if data.is_external:
        raise HTTPException(
            status_code=400,
            detail="External members are not allowed; pick a doctor active in this clinic",
        )
    if data.user_id is None:
        raise HTTPException(
            status_code=400,
            detail="user_id is required (member must be a doctor in this clinic)",
        )

    candidate = db.query(User).filter(User.id == data.user_id).first()
    if not candidate or candidate.role != "doctor":
        raise HTTPException(status_code=404, detail="Doctor user not found")

    active_membership = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == data.user_id,
            DoctorClinicMembership.clinic_id == team.clinic_id,
            DoctorClinicMembership.status == "active",
        )
        .first()
    )
    if not active_membership:
        raise HTTPException(
            status_code=403,
            detail="Doctor is not active in the team's clinic",
        )

    already_member = (
        db.query(MdtMember)
        .filter(
            MdtMember.team_id == team_id,
            MdtMember.user_id == data.user_id,
            MdtMember.is_active == True,
        )
        .first()
    )
    if already_member:
        raise HTTPException(
            status_code=400,
            detail="Doctor is already an active member of this MDT team",
        )

    if not data.name.strip():
        data.name = candidate.full_name or "Doctor"

    member_name = data.name.strip()
    if not member_name:
        raise HTTPException(status_code=400, detail="name is required")

    specialty = data.specialty.strip() if isinstance(data.specialty, str) else data.specialty
    if specialty == "":
        specialty = None

    member = MdtMember(
        team_id=team_id,
        user_id=data.user_id,
        name=member_name,
        role=data.role,
        specialty=specialty,
        phone=data.phone,
        is_external=False,
        external_organization=None,
    )
    db.add(member)
    db.commit()
    db.refresh(member)

    # Notify the invited doctor (tier 2 push).
    if member.user_id and member.user_id != current_user.id:
        from app.services.notification_router import notify

        team_obj = db.query(MdtTeam).filter(MdtTeam.id == team_id).first()
        notify(
            db,
            "mdt_invitation",
            doctor_user_id=member.user_id,
            template_key="mdt_team_invitation",
            template_params={
                "team_name": team_obj.team_name if team_obj else "MDT team",
            },
            reference_type="mdt_team",
            reference_id=team_id,
            dedup_ref_key=f"team:{team_id}:invite:{member.user_id}",
        )

    return member


@router.get("/teams/{team_id}/eligible-doctors", response_model=List[EligibleDoctorResponse])
def get_eligible_doctors(
    team_id: int,
    search: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """List active doctors in the same clinic that are not yet active members of the MDT team."""
    team = db.query(MdtTeam).filter(MdtTeam.id == team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_TEAM_NOT_FOUND))

    # Get clinic_id from team's patient
    team_clinic_id = _get_team_clinic_id(db, team_id)
    _verify_mdt_access(db, team_id, current_user, clinic_id)

    active_member_user_ids = {
        member_user_id
        for (member_user_id,) in db.query(MdtMember.user_id)
        .filter(
            MdtMember.team_id == team_id,
            MdtMember.is_active == True,
            MdtMember.user_id.isnot(None),
        )
        .all()
    }

    query = (
        db.query(User, Doctor)
        .join(
            DoctorClinicMembership,
            DoctorClinicMembership.doctor_user_id == User.id,
        )
        .outerjoin(Doctor, Doctor.user_id == User.id)
        .filter(
            User.role == "doctor",
            User.is_active == True,
            DoctorClinicMembership.clinic_id == team_clinic_id,
            DoctorClinicMembership.status == "active",
        )
        .order_by(User.id.asc())
    )

    if active_member_user_ids:
        query = query.filter(~User.id.in_(active_member_user_ids))

    # full_name is an @property on User (encrypted field), so SQL-level ilike/order
    # is not supported. Apply search/sort in Python after fetching eligible rows.
    if search:
        needle = search.strip().lower()
        if needle and len(needle) < ELIGIBLE_DOCTOR_SEARCH_MIN_CHARS:
            return []
        rows = [
            (user, doctor)
            for user, doctor in query.all()
            if needle in (user.full_name or "").lower()
        ]
        rows.sort(key=lambda row: ((row[0].full_name or "").lower(), row[0].id))
        rows = rows[offset : offset + limit]
    else:
        rows = query.offset(offset).limit(limit).all()
    return [
        EligibleDoctorResponse(
            user_id=user.id,
            full_name=user.full_name,
            specialty=public_specialty(doctor.specialty if doctor else None),
            is_verified=bool(doctor.is_verified) if doctor else False,
        )
        for user, doctor in rows
    ]


@router.get("/teams/{team_id}/members", response_model=List[MdtMemberResponse])
def get_team_members(
    team_id: int,
    include_inactive: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get MDT team members."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)
    query = db.query(MdtMember).filter(MdtMember.team_id == team_id)
    if not include_inactive:
        query = query.filter(MdtMember.is_active == True)
    return query.order_by(desc(MdtMember.joined_at)).offset(offset).limit(limit).all()


@router.get("/members/{member_id}", response_model=MdtMemberResponse)
def get_team_member(
    member_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get details of a specific MDT team member."""
    member = db.query(MdtMember).filter(MdtMember.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_MEMBER_NOT_FOUND))
    _verify_mdt_access(db, member.team_id, current_user, clinic_id)
    return member


@router.patch("/members/{member_id}", response_model=MdtMemberResponse)
def update_team_member(
    member_id: int,
    data: MdtMemberUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update MDT team member details."""
    member = db.query(MdtMember).filter(MdtMember.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_MEMBER_NOT_FOUND))
    _verify_mdt_access(db, member.team_id, current_user, clinic_id)

    if data.name is not None:
        cleaned_name = data.name.strip()
        if not cleaned_name:
            raise HTTPException(status_code=400, detail="name is required")
        member.name = cleaned_name
    if data.role is not None:
        member.role = data.role
    if data.specialty is not None:
        member.specialty = data.specialty.strip() or None
    if data.phone is not None:
        member.phone = data.phone
    if data.is_external is not None:
        if data.is_external and member.user_id is not None:
            raise HTTPException(status_code=400, detail="Linked user member cannot be external")
        member.is_external = data.is_external
    if data.external_organization is not None:
        member.external_organization = data.external_organization
    if data.is_active is not None:
        member.is_active = data.is_active

    db.commit()
    db.refresh(member)
    return member


@router.delete("/members/{member_id}", response_model=StatusResponse)
def remove_team_member(
    member_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Remove a member from MDT team. Only team lead can remove members."""
    member = db.query(MdtMember).filter(MdtMember.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_MEMBER_NOT_FOUND))

    # Get the team to check lead_doctor_id
    team = db.query(MdtTeam).filter(MdtTeam.id == member.team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_TEAM_NOT_FOUND))

    # Only team lead or admin can remove members
    if team.lead_doctor_id != current_user.id:
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_TEAM_LEAD_CAN_REMOVE)
        )

    _verify_mdt_access(db, member.team_id, current_user, clinic_id)
    member.is_active = False
    db.commit()

    return {"status": "success", "message": "Member removed"}


@router.post("/meetings", response_model=MdtMeetingResponse)
def create_meeting(
    data: MdtMeetingCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Schedule an MDT meeting and notify the invited participants.

    Invitees list is validated up-front against clinic membership so we
    never silently accept cross-tenant user ids. On success:
      - each invited user gets a ``mdt_meeting`` Notification
      - the patient gets a Notification (unless ``notify_patient=False``)
      - the full list of recipients (minus the actor) is stored on
        ``MdtMeeting.invited_user_ids`` for later reschedule/cancel.
    """
    team = db.query(MdtTeam).filter(MdtTeam.id == data.team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_TEAM_NOT_FOUND))
    _verify_mdt_access(db, data.team_id, current_user, clinic_id)

    validated_invites = _validate_invite_user_ids(db, team, clinic_id, data.invite_user_ids)

    meeting = MdtMeeting(
        team_id=data.team_id,
        meeting_date=data.meeting_date,
        meeting_type=data.meeting_type,
        agenda=data.agenda,
        duration_minutes=data.duration_minutes,
        invited_user_ids=validated_invites or None,
        created_by=current_user.id,
    )
    db.add(meeting)
    db.flush()  # populate meeting.id for Notification.reference_id

    targets = _meeting_notification_targets(db, team, meeting, notify_patient=data.notify_patient)
    _dispatch_meeting_notifications(
        db,
        meeting,
        team,
        action="invited",
        user_ids=targets,
        actor_id=int(current_user.id),
    )
    db.commit()
    db.refresh(meeting)

    return meeting


@router.get("/meetings/team/{team_id}", response_model=List[MdtMeetingResponse])
def get_team_meetings(
    team_id: int,
    status: Optional[str] = None,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get all meetings for a team."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)
    query = db.query(MdtMeeting).filter(MdtMeeting.team_id == team_id)

    if status:
        normalized_status = status.strip().lower()
        if normalized_status not in MEETING_STATUSES:
            raise HTTPException(status_code=422, detail=f"Invalid status filter: {status}")
        query = query.filter(MdtMeeting.status == normalized_status)

    meetings = query.order_by(desc(MdtMeeting.meeting_date)).offset(skip).limit(limit).all()
    _auto_complete_meetings(db, meetings)
    return meetings


@router.get("/meetings/{meeting_id}", response_model=MdtMeetingResponse)
def get_meeting(
    meeting_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get MDT meeting details."""
    meeting = db.query(MdtMeeting).filter(MdtMeeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_MEETING_NOT_FOUND))
    _verify_mdt_access(db, meeting.team_id, current_user, clinic_id)
    _auto_complete_meetings(db, [meeting])
    return meeting


@router.put("/meetings/{meeting_id}", response_model=MdtMeetingResponse)
def update_meeting(
    meeting_id: int,
    data: MdtMeetingUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update an MDT meeting: status, reschedule, duration, agenda, notes.

    Behaviors worth calling out:
      - Status transitions also stamp started_at / ended_at (see
        ``_apply_status_transition``) so the UI can render duration.
      - Changing meeting_date on a scheduled meeting triggers a
        rescheduled-notification to every original invitee + patient.
      - Setting status=cancelled triggers a cancelled-notification.
    """
    meeting = db.query(MdtMeeting).filter(MdtMeeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_MEETING_NOT_FOUND))
    _verify_mdt_access(db, meeting.team_id, current_user, clinic_id)
    team = db.query(MdtTeam).filter(MdtTeam.id == meeting.team_id).first()

    # --- status + timestamp bookkeeping --------------------------------------
    status_transitioned_to: Optional[str] = None
    if data.status:
        new_status = data.status

        # Completing a meeting is a dedicated lifecycle action: callers must
        # send only {"status": "completed"} in this request.
        if (meeting.status or "scheduled").lower() != "completed" and new_status == "completed":
            extra_fields = {
                field_name for field_name in data.model_fields_set if field_name != "status"
            }
            if extra_fields:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "When completing a meeting, only 'status' may be updated in the same request"
                    ),
                )

        if not _is_valid_meeting_status_transition(meeting.status, new_status):
            raise HTTPException(
                status_code=409,
                detail=f"Invalid meeting status transition: {meeting.status} -> {new_status}",
            )

        # Security: only meeting creator or admin can change status to completed or cancelled
        if (
            new_status in ("completed", "cancelled")
            and (meeting.status or "scheduled").lower() != new_status
        ):
            if meeting.created_by != current_user.id:
                raise HTTPException(
                    status_code=403,
                    detail="Only the meeting creator or admin can end or cancel the meeting",
                )

        if (meeting.status or "scheduled").lower() != new_status:
            status_transitioned_to = new_status
        _apply_status_transition(meeting, new_status)

    # --- core details restriction --------------------------------------------
    is_frozen = (meeting.status or "scheduled").lower() in ("completed", "cancelled")

    rescheduled = False
    if data.meeting_date is not None:
        if is_frozen and data.meeting_date != meeting.meeting_date:
            raise HTTPException(
                status_code=409,
                detail="Cannot reschedule a completed or cancelled meeting",
            )
        if data.meeting_date != meeting.meeting_date:
            rescheduled = True
        meeting.meeting_date = data.meeting_date

    if data.duration_minutes is not None:
        if is_frozen and data.duration_minutes != meeting.duration_minutes:
            raise HTTPException(
                status_code=409,
                detail="Cannot change duration of a completed or cancelled meeting",
            )
        meeting.duration_minutes = data.duration_minutes

    if data.agenda is not None:
        new_agenda = data.agenda.strip() or None
        if is_frozen and new_agenda != meeting.agenda:
            raise HTTPException(
                status_code=409,
                detail="Cannot change agenda of a completed or cancelled meeting",
            )
        meeting.agenda = new_agenda
    if data.meeting_type is not None:
        if is_frozen and data.meeting_type != meeting.meeting_type:
            raise HTTPException(
                status_code=409,
                detail="Cannot change type of a completed or cancelled meeting",
            )
        meeting.meeting_type = data.meeting_type
    if data.discussion_notes is not None:
        meeting.discussion_notes = data.discussion_notes
    if data.decisions is not None:
        meeting.decisions = data.decisions
    if data.action_items is not None:
        meeting.action_items = data.action_items
    if data.attendees is not None:
        meeting.attendees = data.attendees
    if data.follow_up_date is not None:
        if data.follow_up_date <= meeting.meeting_date:
            raise HTTPException(
                status_code=400,
                detail="follow_up_date must be after meeting_date",
            )
        meeting.follow_up_date = data.follow_up_date
    if data.follow_up_notes is not None:
        meeting.follow_up_notes = data.follow_up_notes

    # --- notifications -------------------------------------------------------
    if team is not None:
        if status_transitioned_to == "cancelled":
            targets = _meeting_notification_targets(db, team, meeting, notify_patient=True)
            _dispatch_meeting_notifications(
                db,
                meeting,
                team,
                action="cancelled",
                user_ids=targets,
                actor_id=int(current_user.id),
            )
        elif rescheduled:
            targets = _meeting_notification_targets(db, team, meeting, notify_patient=True)
            _dispatch_meeting_notifications(
                db,
                meeting,
                team,
                action="rescheduled",
                user_ids=targets,
                actor_id=int(current_user.id),
            )

    db.commit()
    db.refresh(meeting)

    return meeting


@router.delete("/meetings/{meeting_id}", response_model=StatusResponse)
def cancel_meeting(
    meeting_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Cancel a meeting and notify every original invitee + patient."""
    meeting = db.query(MdtMeeting).filter(MdtMeeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_MEETING_NOT_FOUND))
    _verify_mdt_access(db, meeting.team_id, current_user, clinic_id)
    if meeting.status == "completed":
        raise HTTPException(status_code=409, detail="Completed meeting cannot be cancelled")
    if meeting.status == "cancelled":
        return {"status": "success", "message": "Meeting already cancelled"}
    team = db.query(MdtTeam).filter(MdtTeam.id == meeting.team_id).first()
    meeting.status = "cancelled"
    if team is not None:
        targets = _meeting_notification_targets(db, team, meeting, notify_patient=True)
        _dispatch_meeting_notifications(
            db,
            meeting,
            team,
            action="cancelled",
            user_ids=targets,
            actor_id=int(current_user.id),
        )
    db.commit()
    return {"status": "success", "message": "Meeting cancelled"}


@router.post("/meetings/{meeting_id}/recording", response_model=StatusResponse)
def update_meeting_recording(
    meeting_id: int,
    data: MeetingRecordingUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update recording details for an MDT meeting."""
    meeting = db.query(MdtMeeting).filter(MdtMeeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_MEETING_NOT_FOUND))

    _verify_mdt_access(db, meeting.team_id, current_user, clinic_id)

    # Only tracking meeting creator or team lead for recording modifications
    is_host = getattr(meeting, "created_by", None) == current_user.id
    if not is_host:
        raise HTTPException(
            status_code=403, detail="Only meeting host or admin can update recording details"
        )

    meeting.is_recorded = data.is_recorded
    if data.recording_url is not None:
        meeting.recording_url = data.recording_url

    db.commit()
    return {"status": "success", "message": "Recording details updated"}


@router.post(
    "/meetings/{meeting_id}/join", response_model=MdtMeetingJoinResponse, tags=["MDT Meeting"]
)
def join_mdt_meeting(
    meeting_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Join MDT meeting via Zoom Video SDK. Returns JWT token.
    Only team members can join. Meeting creator gets host role (role=1), others get participant role (role=0).
    """
    meeting = db.query(MdtMeeting).filter(MdtMeeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    team = meeting.team
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")

    # Verify access to team
    _verify_mdt_access(db, team.id, current_user, clinic_id)

    if meeting.status in ["cancelled", "completed"]:
        raise HTTPException(
            status_code=400, detail="Cannot join a meeting that is completed or cancelled."
        )

    meeting_status = (meeting.status or "scheduled").lower()
    if meeting.meeting_date and meeting_status == "scheduled":
        m_date = _to_utc(meeting.meeting_date)
        now = datetime.now(timezone.utc)
        # 5 daqiqa oldin kirishga ruxsat beramiz (kamera/mikrofon sozlash uchun)
        if now < m_date - timedelta(minutes=5):
            raise HTTPException(status_code=403, detail="Cannot join the meeting before it starts.")

    # Any authorized participant joining starts the meeting lifecycle.
    if meeting_status == "scheduled":
        _apply_status_transition(meeting, "in_progress")
        db.commit()
        db.refresh(meeting)

    # Prefer canonical field; keep fallback for legacy rows.
    meeting_creator_id = getattr(meeting, "created_by", None)
    if meeting_creator_id is None:
        meeting_creator_id = getattr(meeting, "assigned_by_user_id", None)
    is_host = meeting_creator_id == current_user.id

    # Generate Zoom Video SDK token
    session_name = f"mdt_{meeting.id}"
    token = generate_video_sdk_token(
        session_name=session_name,
        role=1 if is_host else 0,
        user_identity=str(current_user.id),
        session_key=str(clinic_id),
    )

    if not token:
        raise HTTPException(status_code=503, detail="Video service is temporarily unavailable")

    return {
        "status": meeting.status,
        "meeting_id": meeting.id,
        "video_sdk": {
            "token": token,
            "session_name": session_name,
        },
        "permissions": _build_mdt_zoom_permissions(is_host=is_host),
    }


@router.post("/notes", response_model=MdtNoteResponse)
def create_note(
    data: MdtNoteCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Add a note to MDT team."""
    team = db.query(MdtTeam).filter(MdtTeam.id == data.team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.MDT_TEAM_NOT_FOUND))
    _verify_mdt_access(db, data.team_id, current_user, clinic_id)
    # Get author's role in team
    member = (
        db.query(MdtMember)
        .filter(MdtMember.team_id == data.team_id, MdtMember.user_id == current_user.id)
        .first()
    )

    note = MdtNote(
        team_id=data.team_id,
        meeting_id=data.meeting_id,
        author_id=current_user.id,
        author_role=member.role if member else current_user.role,
        note_type=data.note_type,
        content=data.content,
        is_urgent=data.is_urgent,
        requires_response=data.requires_response,
    )
    db.add(note)
    db.commit()
    db.refresh(note)

    # Consolidated MDT activity event. Urgent notes promote to high priority
    # via template_params (router still tier 2; severity is derived).
    from app.services.notification_router import notify

    team_name = getattr(getattr(note, "team", None), "name", "") or ""
    author_name = getattr(current_user, "full_name", "") or f"Dr.#{current_user.id}"
    snippet = (note.content or "")[:80]
    members = (
        db.query(MdtMember)
        .filter(
            MdtMember.team_id == data.team_id,
            MdtMember.is_active == True,  # noqa: E712
        )
        .all()
    )
    for m in members:
        if m.user_id == current_user.id:
            continue
        notify(
            db,
            "mdt_activity",
            doctor_user_id=m.user_id,
            template_key="mdt_activity",
            template_params={
                "team_name": team_name,
                "kind": "note",
                "author": author_name,
                "snippet": snippet,
            },
            reference_type="mdt_note",
            reference_id=note.id,
            dedup_ref_key=f"team:{data.team_id}:note",
        )

    return note


@router.get("/notes/team/{team_id}", response_model=List[MdtNoteResponse])
def get_team_notes(
    team_id: int,
    note_type: Optional[str] = None,
    urgent_only: bool = False,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get all notes for a team."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)
    query = db.query(MdtNote).filter(MdtNote.team_id == team_id)

    if note_type:
        query = query.filter(MdtNote.note_type == note_type)
    if urgent_only:
        query = query.filter(MdtNote.is_urgent == True)

    notes = query.order_by(desc(MdtNote.created_at)).offset(skip).limit(limit).all()
    return notes


@router.patch("/notes/{note_id}", response_model=MdtNoteResponse)
def update_note(
    note_id: int,
    data: MdtNoteUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update MDT note."""
    note = db.query(MdtNote).filter(MdtNote.id == note_id).first()
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    _verify_mdt_access(db, note.team_id, current_user, clinic_id)

    if note.author_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only author or admin can edit note")

    if data.note_type is not None:
        note.note_type = data.note_type
    if data.content is not None:
        cleaned_content = data.content.strip()
        if not cleaned_content:
            raise HTTPException(status_code=400, detail="content is required")
        note.content = cleaned_content
    if data.is_urgent is not None:
        note.is_urgent = data.is_urgent
    if data.requires_response is not None:
        note.requires_response = data.requires_response

    db.commit()
    db.refresh(note)
    return note


@router.delete("/notes/{note_id}", response_model=StatusResponse)
def delete_note(
    note_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Delete MDT note."""
    note = db.query(MdtNote).filter(MdtNote.id == note_id).first()
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    _verify_mdt_access(db, note.team_id, current_user, clinic_id)

    if note.author_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only author or admin can delete note")

    db.delete(note)
    db.commit()
    return {"status": "success", "message": "Note deleted"}


@router.get("/teams/{team_id}/chat/messages", response_model=List[MdtChatMessageResponse])
def get_team_chat_messages(
    team_id: int,
    cursor: Optional[int] = None,
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get MDT group chat history (paginated with cursor)."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)
    query = db.query(MdtChatMessage).filter(
        MdtChatMessage.team_id == team_id,
        MdtChatMessage.is_deleted == False,
    )
    if cursor is not None:
        query = query.filter(MdtChatMessage.id < cursor)
    rows = query.order_by(desc(MdtChatMessage.id)).limit(limit).all()
    rows.reverse()
    return [_build_chat_message_response(db, row, current_user.id) for row in rows]


@router.post("/teams/{team_id}/chat/messages", response_model=MdtChatMessageResponse)
def send_team_chat_message(
    team_id: int,
    data: MdtChatMessageCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Send MDT group chat message with optional reply."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)

    content = data.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="content is required")

    if data.reply_to_message_id is not None:
        reply = (
            db.query(MdtChatMessage)
            .filter(
                MdtChatMessage.id == data.reply_to_message_id,
                MdtChatMessage.team_id == team_id,
                MdtChatMessage.is_deleted == False,
            )
            .first()
        )
        if not reply:
            raise HTTPException(status_code=404, detail="Reply target message not found")

    message = MdtChatMessage(
        team_id=team_id,
        sender_id=current_user.id,
        message_type=data.message_type or "text",
        content=content,
        reply_to_message_id=data.reply_to_message_id,
    )
    db.add(message)
    db.commit()
    db.refresh(message)

    read_receipt = (
        db.query(MdtChatMessageRead)
        .filter(
            MdtChatMessageRead.message_id == message.id,
            MdtChatMessageRead.user_id == current_user.id,
        )
        .first()
    )
    if not read_receipt:
        db.add(MdtChatMessageRead(message_id=message.id, user_id=current_user.id))
        db.commit()

    # Fan out tier-2 push to every other MDT member.
    _team_obj = db.query(MdtTeam).filter(MdtTeam.id == team_id).first()
    _team_name = (getattr(_team_obj, "name", None) or "") if _team_obj else ""
    _sender_name = getattr(current_user, "full_name", None) or f"Dr.#{current_user.id}"
    _notify_mdt_chat_recipients(
        db,
        team_id=team_id,
        message_id=message.id,
        sender_id=current_user.id,
        sender_name=_sender_name,
        team_name=_team_name,
        preview=content,
    )

    return _build_chat_message_response(db, message, current_user.id)


def _notify_mdt_chat_recipients(
    db: Session,
    *,
    team_id: int,
    message_id: int,
    sender_id: int,
    sender_name: str,
    team_name: str,
    preview: str,
) -> None:
    """Send tier-2 chat-message notification to every MDT member except sender."""
    from app.services.notification_router import notify  # local import (avoid cycle)

    members = (
        db.query(MdtMember)
        .filter(
            MdtMember.team_id == team_id,
            MdtMember.is_active == True,  # noqa: E712
        )
        .all()
    )
    snippet = preview if len(preview) <= 80 else preview[:77].rstrip() + "..."
    for m in members:
        if m.user_id == sender_id:
            continue
        notify(
            db,
            "mdt_activity",
            doctor_user_id=m.user_id,
            template_key="mdt_activity",
            template_params={
                "team_name": team_name,
                "kind": "chat",
                "author": sender_name,
                "snippet": snippet,
            },
            reference_type="mdt_chat_message",
            reference_id=message_id,
            dedup_ref_key=f"team:{team_id}",  # coalesce per team thread
        )


@router.post("/teams/{team_id}/chat/messages/{message_id}/read", response_model=StatusResponse)
def mark_team_chat_message_read(
    team_id: int,
    message_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Mark a single MDT chat message as read for current user."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)
    message = (
        db.query(MdtChatMessage)
        .filter(
            MdtChatMessage.id == message_id,
            MdtChatMessage.team_id == team_id,
            MdtChatMessage.is_deleted == False,
        )
        .first()
    )
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    read_receipt = (
        db.query(MdtChatMessageRead)
        .filter(
            MdtChatMessageRead.message_id == message_id,
            MdtChatMessageRead.user_id == current_user.id,
        )
        .first()
    )
    if not read_receipt:
        db.add(MdtChatMessageRead(message_id=message_id, user_id=current_user.id))
        db.commit()

    return {"status": "success", "message": "Message marked as read"}


@router.get("/teams/{team_id}/chat/unread-count", response_model=MdtChatUnreadCountResponse)
def get_team_chat_unread_count(
    team_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get unread MDT chat message count for current user."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)
    count = (
        db.query(func.count(MdtChatMessage.id))
        .outerjoin(
            MdtChatMessageRead,
            and_(
                MdtChatMessageRead.message_id == MdtChatMessage.id,
                MdtChatMessageRead.user_id == current_user.id,
            ),
        )
        .filter(
            MdtChatMessage.team_id == team_id,
            MdtChatMessage.sender_id != current_user.id,
            MdtChatMessage.is_deleted == False,
            MdtChatMessageRead.id.is_(None),
        )
        .scalar()
        or 0
    )
    return {"unread_count": count}


@router.patch("/teams/{team_id}/chat/messages/{message_id}", response_model=MdtChatMessageResponse)
def edit_team_chat_message(
    team_id: int,
    message_id: int,
    data: MdtChatMessageUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Edit an MDT chat message (sender only, within 1 day)."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)
    message = (
        db.query(MdtChatMessage)
        .filter(
            MdtChatMessage.id == message_id,
            MdtChatMessage.team_id == team_id,
            MdtChatMessage.is_deleted == False,
        )
        .first()
    )
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    if message.sender_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only sender can edit message")

    now_utc = datetime.now(timezone.utc)
    created_at_utc = _to_utc(message.created_at)
    elapsed = (now_utc - created_at_utc).total_seconds()
    if elapsed > MDT_CHAT_EDIT_WINDOW_SECONDS:
        raise HTTPException(status_code=400, detail="Cannot edit message after 1 day")

    content = data.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="content is required")

    message.content = content
    message.edited_at = now_utc
    db.commit()
    db.refresh(message)

    return _build_chat_message_response(db, message, current_user.id)


@router.delete("/teams/{team_id}/chat/messages/{message_id}", response_model=StatusResponse)
def delete_team_chat_message(
    team_id: int,
    message_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Soft-delete an MDT chat message (sender or admin only)."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)
    message = (
        db.query(MdtChatMessage)
        .filter(
            MdtChatMessage.id == message_id,
            MdtChatMessage.team_id == team_id,
            MdtChatMessage.is_deleted == False,
        )
        .first()
    )
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    if message.sender_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only sender or admin can delete message")

    message.is_deleted = True
    db.commit()
    return {"status": "success", "message": "Message deleted"}


@router.post("/teams/{team_id}/chat/messages/mark-read", response_model=StatusResponse)
def batch_mark_team_chat_messages_read(
    team_id: int,
    data: MdtChatMessageReadRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Mark multiple MDT chat messages as read for the current user."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)

    for mid in data.message_ids:
        msg = (
            db.query(MdtChatMessage)
            .filter(
                MdtChatMessage.id == mid,
                MdtChatMessage.team_id == team_id,
                MdtChatMessage.is_deleted == False,
            )
            .first()
        )
        if not msg:
            continue

        existing = (
            db.query(MdtChatMessageRead)
            .filter(
                MdtChatMessageRead.message_id == mid,
                MdtChatMessageRead.user_id == current_user.id,
            )
            .first()
        )
        if not existing:
            db.add(MdtChatMessageRead(message_id=mid, user_id=current_user.id))

    db.commit()
    return {"status": "success", "message": "Messages marked as read"}


@router.post("/teams/{team_id}/chat/upload", response_model=MdtChatMessageResponse)
async def upload_team_chat_file(
    team_id: int,
    file: UploadFile = File(...),
    reply_to_message_id: Optional[int] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Upload a file/image and create a chat message."""
    await db_in_thread(lambda: _verify_mdt_access(db, team_id, current_user, clinic_id))

    if not file.filename:
        raise HTTPException(status_code=400, detail="filename is required")

    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in MDT_CHAT_ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"File type .{ext} not allowed")

    content_bytes = await file.read()
    if len(content_bytes) > MDT_CHAT_MAX_FILE_BYTES:
        raise HTTPException(
            status_code=413, detail=f"File too large. Maximum {MDT_CHAT_MAX_FILE_MB} MB"
        )

    if reply_to_message_id is not None:
        reply = await db_in_thread(
            lambda: (
                db.query(MdtChatMessage)
                .filter(
                    MdtChatMessage.id == reply_to_message_id,
                    MdtChatMessage.team_id == team_id,
                    MdtChatMessage.is_deleted == False,
                )
                .first()
            )
        )
        if not reply:
            raise HTTPException(status_code=404, detail="Reply target message not found")

    safe_name = f"{uuid.uuid4().hex}.{ext}"
    try:
        team_dir = mdt_chat_dir(team_id)
    except StorageUnavailable as exc:
        # One upload degrades; the API stays up. Placing this write inside the
        # source tree previously made an unwritable volume a boot failure.
        logger.error("mdt_chat_upload_storage_unavailable team_id=%s", team_id)
        raise HTTPException(status_code=503, detail="File storage is unavailable") from exc
    file_path = team_dir / safe_name
    file_path.write_bytes(content_bytes)

    message_type = "image" if ext in {"jpg", "jpeg", "png", "gif", "webp"} else "file"
    display_content = f"{file.filename}|{safe_name}|{len(content_bytes)}"

    def _record() -> MdtChatMessageResponse:
        message = MdtChatMessage(
            team_id=team_id,
            sender_id=current_user.id,
            message_type=message_type,
            content=display_content,
            reply_to_message_id=reply_to_message_id,
        )
        db.add(message)
        db.commit()
        db.refresh(message)

        read_receipt = (
            db.query(MdtChatMessageRead)
            .filter(
                MdtChatMessageRead.message_id == message.id,
                MdtChatMessageRead.user_id == current_user.id,
            )
            .first()
        )
        if not read_receipt:
            db.add(MdtChatMessageRead(message_id=message.id, user_id=current_user.id))
            db.commit()

        return _build_chat_message_response(db, message, current_user.id)

    return await db_in_thread(_record)


@router.get("/teams/{team_id}/chat/files/{filename}", response_model=GenericEndpointResponse)
def get_team_chat_file(
    team_id: int,
    filename: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Download/view an MDT chat file."""
    _verify_mdt_access(db, team_id, current_user, clinic_id)
    file_path = upload_root() / "mdt_chat" / str(team_id) / filename
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(file_path)


# NOTE: registered directly on the FastAPI app in main.py to bypass the
# MDT router's role dependency (HTTPBearer-based, incompatible with WS).
# Auth runs inside via _get_user_from_token + _verify_mdt_access.
async def mdt_chat_websocket(
    websocket: WebSocket,
    token: Optional[str] = Query(None),
    team_id: int = Query(...),
):
    """
    MDT group chat WebSocket.

    Events (Client -> Server):
      {"type":"send","content":"...","message_type":"text","reply_to_message_id":123}
      {"type":"mark_read","message_ids":[1,2,3]}
      {"type":"typing"}
      {"type":"stop_typing"}
    """
    # Every database interaction below opens and closes its own session in the
    # threadpool (db_in_fresh_session). A socket lives for minutes and must not
    # hold a pooled connection, or an open transaction, while it waits on the
    # client or run a query on the event loop.
    user: Optional[User] = None
    try:
        # Token from Sec-WebSocket-Protocol header (log-safe) or deprecated
        # ?token= query param (SEC-004); echo the sentinel subprotocol on accept.
        token, _ws_subprotocol = extract_ws_token(websocket, query_token=token)
        try:
            if not token:
                raise HTTPException(status_code=401, detail="Invalid token")
            token_payload, user = await db_in_fresh_session(
                SessionLocal, lambda db: require_live_websocket_session(db, token)
            )
        except HTTPException:
            await websocket.close(code=4001, reason="Invalid token")
            return

        def _team_clinic(db) -> int:
            clinic_id = _get_team_clinic_id(db, team_id)
            require_token_clinic(token_payload, clinic_id)
            _verify_mdt_access(db, team_id, user, clinic_id)
            return clinic_id

        try:
            clinic_id = await db_in_fresh_session(SessionLocal, _team_clinic)
        except HTTPException as exc:
            await websocket.close(
                code=4001 if exc.status_code == 401 else 4003,
                reason="Access denied",
            )
            return

        await chat_manager.connect(
            websocket,
            team_id,
            user.id,
            token,
            clinic_id,
            subprotocol=_ws_subprotocol,
        )

        def _reauthorize(db) -> User:
            live_payload, live_user = require_live_websocket_session(db, token)
            live_clinic_id = _get_team_clinic_id(db, team_id)
            require_token_clinic(live_payload, live_clinic_id)
            _verify_mdt_access(db, team_id, live_user, live_clinic_id)
            if live_clinic_id != clinic_id:
                raise HTTPException(status_code=403, detail="Clinic context changed")
            return live_user

        try:
            while True:
                payload = await websocket.receive_json()
                try:
                    user = await db_in_fresh_session(SessionLocal, _reauthorize)
                except HTTPException as exc:
                    await websocket.close(
                        code=4403 if exc.status_code == 403 else 4001,
                        reason="Authorization expired",
                    )
                    return
                event_type = payload.get("type")

                if event_type == "send":
                    content = str(payload.get("content", "")).strip()
                    message_type = str(payload.get("message_type", "text") or "text")
                    reply_to_message_id = payload.get("reply_to_message_id")
                    if not content:
                        await websocket.send_json(
                            {"type": "error", "detail": "content is required"}
                        )
                        continue

                    def _send(db) -> Optional[dict]:
                        if reply_to_message_id is not None:
                            reply_msg = (
                                db.query(MdtChatMessage)
                                .filter(
                                    MdtChatMessage.id == int(reply_to_message_id),
                                    MdtChatMessage.team_id == team_id,
                                    MdtChatMessage.is_deleted == False,
                                )
                                .first()
                            )
                            if not reply_msg:
                                return None

                        message = MdtChatMessage(
                            team_id=team_id,
                            sender_id=user.id,
                            message_type=message_type,
                            content=content,
                            reply_to_message_id=int(reply_to_message_id)
                            if reply_to_message_id is not None
                            else None,
                        )
                        db.add(message)
                        db.commit()
                        db.refresh(message)

                        read_receipt = (
                            db.query(MdtChatMessageRead)
                            .filter(
                                MdtChatMessageRead.message_id == message.id,
                                MdtChatMessageRead.user_id == user.id,
                            )
                            .first()
                        )
                        if not read_receipt:
                            db.add(MdtChatMessageRead(message_id=message.id, user_id=user.id))
                            db.commit()

                        # mode="json": send_json runs json.dumps, which cannot
                        # encode created_at, and broadcast drops a failed recipient.
                        return _build_chat_message_response(db, message, user.id).model_dump(
                            mode="json"
                        )

                    msg_response = await db_in_fresh_session(SessionLocal, _send)
                    if msg_response is None:
                        await websocket.send_json(
                            {"type": "error", "detail": "Reply target message not found"}
                        )
                        continue
                    await chat_manager.broadcast(team_id, {"type": "message", "data": msg_response})

                elif event_type == "mark_read":
                    mark_payload = MdtChatMessageReadRequest.model_validate(payload)

                    def _mark_read(db) -> List[int]:
                        updated_ids: List[int] = []
                        for raw_id in mark_payload.message_ids:
                            message = (
                                db.query(MdtChatMessage)
                                .filter(
                                    MdtChatMessage.id == raw_id,
                                    MdtChatMessage.team_id == team_id,
                                    MdtChatMessage.is_deleted == False,
                                )
                                .first()
                            )
                            if not message:
                                continue

                            receipt = (
                                db.query(MdtChatMessageRead)
                                .filter(
                                    MdtChatMessageRead.message_id == raw_id,
                                    MdtChatMessageRead.user_id == user.id,
                                )
                                .first()
                            )
                            if not receipt:
                                db.add(MdtChatMessageRead(message_id=raw_id, user_id=user.id))
                                updated_ids.append(raw_id)

                        if updated_ids:
                            db.commit()
                        return updated_ids

                    updated_ids = await db_in_fresh_session(SessionLocal, _mark_read)
                    if updated_ids:
                        await chat_manager.broadcast(
                            team_id,
                            {
                                "type": "read_receipt",
                                "message_ids": updated_ids,
                                "user_id": user.id,
                                "read_at": datetime.now(timezone.utc).isoformat(),
                            },
                            exclude_user_id=user.id,
                        )

                elif event_type in ("typing", "stop_typing"):
                    await chat_manager.broadcast(
                        team_id,
                        {
                            "type": event_type,
                            "user_id": user.id,
                            "user_name": user.full_name,
                        },
                        exclude_user_id=user.id,
                    )

                elif event_type == "ping":
                    await websocket.send_json({"type": "pong"})
                else:
                    await websocket.send_json(
                        {"type": "error", "detail": f"Unknown event type: {event_type}"}
                    )

        except WebSocketDisconnect:
            chat_manager.disconnect(team_id, user.id, websocket)

    finally:
        if user:
            chat_manager.disconnect(team_id, user.id, websocket)
