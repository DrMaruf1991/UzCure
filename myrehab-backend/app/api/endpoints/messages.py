"""In-App Messaging API Endpoints with WebSocket Support"""

from datetime import datetime, timezone
from typing import List, Dict, Literal, Optional, Tuple
import logging
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    Query,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import func

from app.core.config import settings
from app.core.storage import upload_root
from app.db.database import get_db, SessionLocal
from app.api.deps import (
    require_role,
    require_verified_doctor,
    ensure_verified_doctor,
    get_current_clinic_id,
    get_current_user,
)
from app.models.user import User
from app.models.user_session import UserSession
from app.models.patient import Patient
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.message import Message, MessageType
from app.schemas.messages import MessageResponse, ConversationSummary
from app.core.db_thread import db_in_fresh_session, db_in_thread
from app.core.messages import get_message, MessageKey
from app.core.security import decode_token
from app.services.chat_attachments import save_attachment, SavedAttachment
from app.services.message_read_sync import mark_message_notifications_read
from app.api.deps.ws_auth import extract_ws_token
from app.core.websocket_auth import (
    get_token_clinic_id,
    require_live_websocket_session,
    require_token_clinic,
)
from app.schemas.responses import UnreadMessageCountResponse, StatusWithIdResponse

MESSAGE_EDIT_WINDOW_SECONDS = 24 * 3600

logger = logging.getLogger(__name__)
router = APIRouter()


class MessageSendRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)
    # ALERT / SYSTEM / PLAN_UPDATE are written by the server; a client naming
    # one would post a message dressed as a check-in alert or system notice.
    message_type: Literal["text"] = "text"


class MessageEditRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)


# =============================================================================
# Helper Functions
# =============================================================================
def _get_latest_active_patient_relation(
    db: Session, patient_id: int, clinic_id: int, doctor_id: Optional[int] = None
) -> Optional[DoctorPatient]:
    """Return the latest active doctor-patient assignment for a patient in a clinic."""
    query = db.query(DoctorPatient).filter(
        active_assignment_filter(patient_id=patient_id, clinic_id=clinic_id),
    )
    if doctor_id:
        query = query.filter(DoctorPatient.doctor_id == doctor_id)
    return query.order_by(
        DoctorPatient.assigned_at.desc(), DoctorPatient.created_at.desc(), DoctorPatient.id.desc()
    ).first()


def _relation_for_doctor(
    db: Session, doctor_id: int, patient_id: int, clinic_id: int
) -> DoctorPatient:
    rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_id, patient_id=patient_id, clinic_id=clinic_id
            )
        )
        .order_by(
            DoctorPatient.assigned_at.desc(),
            DoctorPatient.created_at.desc(),
            DoctorPatient.id.desc(),
        )
        .first()
    )
    if not rel:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    return rel


def _relation_for_patient(
    db: Session, user: User, clinic_id: int, doctor_id: Optional[int]
) -> DoctorPatient:
    patient = (
        db.query(Patient).filter(Patient.user_id == user.id, Patient.clinic_id == clinic_id).first()
    )
    rel = patient and _get_latest_active_patient_relation(db, patient.id, clinic_id, doctor_id)
    if not rel:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    return rel


# =============================================================================
# WebSocket Connection Manager
# =============================================================================


class ConnectionManager:
    """Manages WebSocket connections per doctor_patient relationship.

    Multi-tab/device: a single user may have several sockets open for one
    conversation. The per-user socket set lets presence stay "online" until
    the *last* socket disconnects.
    """

    def __init__(self):
        # {doctor_patient_id: {user_id: set[WebSocket]}}
        self.active_connections: Dict[int, Dict[int, set]] = {}
        self._socket_auth: Dict[WebSocket, Tuple[str, int]] = {}

    async def connect(
        self,
        websocket: WebSocket,
        doctor_patient_id: int,
        user_id: int,
        token: str,
        clinic_id: int,
    ) -> bool:
        """Register a socket. Returns True if this is the user's first socket in
        this conversation (caller should broadcast presence=online)."""
        conv = self.active_connections.setdefault(doctor_patient_id, {})
        user_sockets = conv.setdefault(user_id, set())
        was_first = not user_sockets
        user_sockets.add(websocket)
        self._socket_auth[websocket] = (token, clinic_id)
        logger.info(
            "WS connected: user=%s conversation=%s sockets=%d first=%s",
            user_id,
            doctor_patient_id,
            len(user_sockets),
            was_first,
        )
        return was_first

    async def disconnect(
        self, doctor_patient_id: int, user_id: int, websocket: Optional[WebSocket] = None
    ) -> bool:
        """Remove a socket. Returns True if this was the user's last socket in
        the conversation (caller should broadcast presence=offline)."""
        conv = self.active_connections.get(doctor_patient_id)
        if not conv:
            return False
        user_sockets = conv.get(user_id)
        if not user_sockets:
            return False
        removed_sockets = list(user_sockets) if websocket is None else [websocket]
        if websocket is None:
            user_sockets.clear()
        else:
            user_sockets.discard(websocket)
        for removed_socket in removed_sockets:
            self._socket_auth.pop(removed_socket, None)
        was_last = not user_sockets
        if was_last:
            conv.pop(user_id, None)
            if not conv:
                self.active_connections.pop(doctor_patient_id, None)
        logger.info(
            "WS disconnected: user=%s conversation=%s last=%s",
            user_id,
            doctor_patient_id,
            was_last,
        )
        return was_last

    def _socket_authorized(
        self, doctor_patient_id: int, user_id: int, websocket: WebSocket
    ) -> bool:
        auth = self._socket_auth.get(websocket)
        if auth is None:
            return False
        token, clinic_id = auth
        db = SessionLocal()
        try:
            payload, user = require_live_websocket_session(db, token)
            require_token_clinic(payload, clinic_id)
            relation = db.query(DoctorPatient).filter(DoctorPatient.id == doctor_patient_id).first()
            if relation is None or int(relation.clinic_id) != clinic_id or user.id != user_id:
                return False
            live_relation = _get_doctor_patient_rel(
                db,
                user,
                relation.patient_id if user.role == "doctor" else None,
                clinic_id,
                relation.doctor_id if user.role == "patient" else None,
            )
            return live_relation is not None and live_relation.id == doctor_patient_id
        except HTTPException:
            return False
        except Exception:
            logger.exception(
                "[ws.chat] recipient authorization failed conversation=%s user=%s",
                doctor_patient_id,
                user_id,
            )
            return False
        finally:
            db.close()

    async def broadcast_to_conversation(
        self, doctor_patient_id: int, message: dict, exclude_user: Optional[int] = None
    ):
        """Send message to all sockets in conversation (optionally exclude one user)."""
        conv = self.active_connections.get(doctor_patient_id)
        if not conv:
            return
        for user_id, sockets in list(conv.items()):
            if exclude_user is not None and user_id == exclude_user:
                continue
            for ws in list(sockets):
                # Re-authorizing a recipient queries the database: keep it off the loop.
                if not await db_in_thread(
                    lambda: self._socket_authorized(doctor_patient_id, user_id, ws)
                ):
                    try:
                        await ws.close(code=4403, reason="Authorization expired")
                    finally:
                        await self.disconnect(doctor_patient_id, user_id, ws)
                    continue
                try:
                    await ws.send_json(message)
                except Exception as e:
                    logger.warning(f"Failed to send to user {user_id}: {e}")
                    await self.disconnect(doctor_patient_id, user_id, ws)

    async def send_to_socket(
        self,
        websocket: WebSocket,
        message: dict,
        doctor_patient_id: int,
        user_id: int,
    ):
        """Send to a single socket (used for joining-side snapshots)."""
        if not await db_in_thread(
            lambda: self._socket_authorized(doctor_patient_id, user_id, websocket)
        ):
            try:
                await websocket.close(code=4403, reason="Authorization expired")
            finally:
                await self.disconnect(doctor_patient_id, user_id, websocket)
            return
        try:
            await websocket.send_json(message)
        except Exception as e:
            logger.warning(f"send_to_socket failed: {e}")

    def online_user_ids(self, doctor_patient_id: int) -> List[int]:
        conv = self.active_connections.get(doctor_patient_id)
        return list(conv.keys()) if conv else []

    async def close_all(self) -> int:
        """Close all active WebSocket connections gracefully.

        Returns the number of connections that were closed.
        Used during application shutdown to notify clients.
        """
        closed = 0
        for dp_id, user_map in list(self.active_connections.items()):
            for user_id, sockets in list(user_map.items()):
                for ws in list(sockets):
                    try:
                        await ws.close(code=1001, reason="Server shutting down")
                        closed += 1
                    except Exception as e:
                        logger.debug(f"WS close error for user {user_id}: {e}")
        self.active_connections.clear()
        self._socket_auth.clear()
        return closed


manager = ConnectionManager()


@router.get("/conversations", response_model=List[ConversationSummary])
def list_conversations(
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """List all patient conversations for doctor.

    N+1 FIX (DB-002): Batch-fetch unread counts and last messages for all
    conversations in two queries instead of 2*N inner-loop queries.
    DoctorPatient already has lazy='joined' for patient/doctor so those
    are loaded with the initial query.
    """
    from sqlalchemy.orm import joinedload as _jl

    rels = (
        db.query(DoctorPatient)
        .options(_jl(DoctorPatient.patient).joinedload(Patient.user))
        .filter(
            active_assignment_filter(doctor_id=current_user.id, clinic_id=clinic_id),
        )
        .all()
    )
    if not rels:
        return []

    rel_ids = [r.id for r in rels]

    # Batch: last message per conversation (single query)
    last_msg_subq = (
        db.query(
            Message.doctor_patient_id,
            func.max(Message.id).label("max_id"),
        )
        .filter(
            Message.doctor_patient_id.in_(rel_ids),
            Message.is_deleted.is_(False),
        )
        .group_by(Message.doctor_patient_id)
        .subquery()
    )
    last_msgs = db.query(Message).join(last_msg_subq, Message.id == last_msg_subq.c.max_id).all()
    last_msg_map = {m.doctor_patient_id: m for m in last_msgs}

    # Batch: unread counts per conversation (single query)
    unread_rows = (
        db.query(
            Message.doctor_patient_id,
            func.count(Message.id).label("cnt"),
        )
        .filter(
            Message.doctor_patient_id.in_(rel_ids),
            Message.sender_role == "patient",
            Message.read_at.is_(None),
            Message.is_deleted.is_(False),
        )
        .group_by(Message.doctor_patient_id)
        .all()
    )
    unread_map = {row.doctor_patient_id: int(row.cnt) for row in unread_rows}

    # Batch: each patient's latest session activity = real "last seen" (the auth
    # dependency stamps UserSession.last_seen_at on every authenticated request).
    patient_user_ids = [rel.patient.user.id for rel in rels if rel.patient and rel.patient.user]
    last_seen_map: dict[int, datetime] = {}
    if patient_user_ids:
        for uid, seen in (
            db.query(UserSession.user_id, func.max(UserSession.last_seen_at))
            .filter(UserSession.user_id.in_(patient_user_ids))
            .group_by(UserSession.user_id)
            .all()
        ):
            last_seen_map[uid] = seen

    conversations = []
    for rel in rels:
        patient = rel.patient
        if not patient:
            continue
        patient_user = patient.user
        last_msg = last_msg_map.get(rel.id)
        unread = unread_map.get(rel.id, 0)
        conversations.append(
            ConversationSummary(
                patient_id=patient.id,
                patient_name=patient_user.full_name if patient_user else "Unknown",
                last_message=_last_message_preview(last_msg),
                last_message_at=last_msg.created_at if last_msg else None,
                unread_count=unread,
                patient_last_seen_at=last_seen_map.get(patient_user.id) if patient_user else None,
            )
        )
    return sorted(conversations, key=lambda x: x.last_message_at or datetime.min, reverse=True)


@router.get("/patient/{patient_id}", response_model=List[MessageResponse])
def get_patient_conversation(
    patient_id: int,
    limit: int = 50,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Get conversation with specific patient."""
    rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=current_user.id, patient_id=patient_id, clinic_id=clinic_id
            ),
        )
        .order_by(
            DoctorPatient.assigned_at.desc(),
            DoctorPatient.created_at.desc(),
            DoctorPatient.id.desc(),
        )
        .first()
    )
    if not rel:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    messages = (
        db.query(Message)
        .filter(
            Message.doctor_patient_id == rel.id,
            Message.is_deleted.is_(False),
        )
        .order_by(Message.created_at.desc())
        .limit(limit)
        .all()
    )
    # NOTIF-001: the conversation and the badge must share ONE definition of
    # "unread". Stamping only Message.read_at left /doctor/today counting a
    # thread the doctor had just finished reading.
    #
    # The cascade covers every incoming message on this page, not only the ones
    # this request flipped: a message already stamped read is precisely the one
    # that may still carry a stale unread notification from before NOTIF-001,
    # and this read is the only occasion anything is in a position to repair
    # it. Both writes commit together, so a failure leaves neither rather than
    # half a transition that no later read would retry.
    incoming_ids = [msg.id for msg in messages if msg.sender_role == "patient"]
    for msg in messages:
        if msg.sender_role == "patient" and not msg.read_at:
            msg.mark_read()
    mark_message_notifications_read(db, user_id=current_user.id, message_ids=incoming_ids)
    db.commit()
    patient = rel.patient
    patient_user = patient.user if patient else None
    patient_name = patient_user.full_name if patient_user else "Patient"
    doctor_name = current_user.full_name or "Doctor"
    ordered = list(reversed(messages))
    return [
        MessageResponse(**_build_message_response(m, current_user, doctor_name, patient_name))
        for m in ordered
    ]


class PatientDoctorRelation(BaseModel):
    doctor_id: int
    doctor_name: str
    relation_role: str
    is_primary: bool
    last_message_at: Optional[datetime] = None
    last_message_preview: Optional[str] = None
    unread_count: int = 0


@router.get("/my/doctors", response_model=List[PatientDoctorRelation])
def list_my_doctors(
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """All active doctor relations for the patient (multi-doctor support)."""
    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == current_user.id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        return []

    rels = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(patient_id=patient.id, clinic_id=clinic_id),
        )
        .order_by(DoctorPatient.assigned_at.desc())
        .all()
    )
    if not rels:
        return []

    rel_ids = [r.id for r in rels]
    last_msg_subq = (
        db.query(Message.doctor_patient_id, func.max(Message.id).label("mid"))
        .filter(
            Message.doctor_patient_id.in_(rel_ids),
            Message.is_deleted.is_(False),
        )
        .group_by(Message.doctor_patient_id)
        .subquery()
    )
    last_msgs = db.query(Message).join(last_msg_subq, Message.id == last_msg_subq.c.mid).all()
    last_by_rel = {m.doctor_patient_id: m for m in last_msgs}

    unread_rows = (
        db.query(Message.doctor_patient_id, func.count(Message.id).label("cnt"))
        .filter(
            Message.doctor_patient_id.in_(rel_ids),
            Message.sender_role == "doctor",
            Message.read_at.is_(None),
            Message.is_deleted.is_(False),
        )
        .group_by(Message.doctor_patient_id)
        .all()
    )
    unread_by_rel = {row.doctor_patient_id: int(row.cnt) for row in unread_rows}

    result: list[PatientDoctorRelation] = []
    for rel in rels:
        doctor = rel.doctor
        doctor_name = doctor.full_name if doctor else "Doctor"
        last = last_by_rel.get(rel.id)
        result.append(
            PatientDoctorRelation(
                doctor_id=rel.doctor_id,
                doctor_name=doctor_name,
                relation_role=rel.role or "primary",
                is_primary=(rel.role or "primary") == "primary",
                last_message_at=last.created_at if last else None,
                last_message_preview=_last_message_preview(last),
                unread_count=unread_by_rel.get(rel.id, 0),
            )
        )
    return result


@router.get("/my", response_model=List[MessageResponse])
def get_my_messages(
    doctor_id: Optional[int] = None,
    limit: int = 50,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Get messages with doctor (patient view)."""
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        return []
    rel = _get_latest_active_patient_relation(db, patient.id, clinic_id, doctor_id)
    if not rel:
        return []
    messages = (
        db.query(Message)
        .filter(
            Message.doctor_patient_id == rel.id,
            Message.is_deleted.is_(False),
        )
        .order_by(Message.created_at.desc())
        .limit(limit)
        .all()
    )
    # Same class on the patient side: the bell badge counts unread
    # notifications, so reading the thread has to clear them too — over the
    # whole page and in one transaction, for the reasons at the doctor's
    # conversation GET above.
    incoming_ids = [msg.id for msg in messages if msg.sender_role == "doctor"]
    for msg in messages:
        if msg.sender_role == "doctor" and not msg.read_at:
            msg.mark_read()
    mark_message_notifications_read(db, user_id=current_user.id, message_ids=incoming_ids)
    db.commit()
    doctor = rel.doctor
    doctor_name = doctor.full_name if doctor else "Doctor"
    patient_name = current_user.full_name or "Patient"
    ordered = list(reversed(messages))
    return [
        MessageResponse(**_build_message_response(m, current_user, doctor_name, patient_name))
        for m in ordered
    ]


@router.post("/send", response_model=MessageResponse)
def send_to_patient(
    background_tasks: BackgroundTasks,
    patient_id: int = Query(...),
    data: MessageSendRequest = ...,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Send a message from doctor to a patient (REST fallback for WS)."""
    rel = _relation_for_doctor(db, current_user.id, patient_id, clinic_id)

    content = data.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="Empty message")

    message = Message(
        doctor_patient_id=rel.id,
        sender_role="doctor",
        sender_id=current_user.id,
        message_type=data.message_type or "text",
        content=content,
    )
    db.add(message)
    db.commit()
    db.refresh(message)

    try:
        from app.services.notification_router import notify

        notify(
            db,
            "doctor_message_to_patient",
            patient_id=patient_id,
            title=current_user.full_name or "Doctor",
            body=content[:180],
            reference_type="message",
            reference_id=message.id,
        )
    except Exception:
        logger.exception("[messages.send] notify failed message_id=%s", message.id)

    patient_obj = rel.patient
    patient_user = patient_obj.user if patient_obj else None
    patient_name = patient_user.full_name if patient_user else "Patient"
    payload = _build_message_response(
        message, current_user, current_user.full_name or "Doctor", patient_name
    )
    # Push to peer's open WS (frontend recomputes is_mine per role).
    background_tasks.add_task(
        manager.broadcast_to_conversation,
        rel.id,
        {"type": "message", "data": payload},
        current_user.id,
    )
    return MessageResponse(**payload)


@router.post("/my/send", response_model=MessageResponse)
def send_to_doctor(
    background_tasks: BackgroundTasks,
    data: MessageSendRequest,
    doctor_id: Optional[int] = None,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Send a message from patient to the assigned doctor (REST fallback for WS)."""
    rel = _relation_for_patient(db, current_user, clinic_id, doctor_id)

    content = data.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="Empty message")

    message = Message(
        doctor_patient_id=rel.id,
        sender_role="patient",
        sender_id=current_user.id,
        message_type=data.message_type or "text",
        content=content,
    )
    db.add(message)
    db.commit()
    db.refresh(message)

    try:
        from app.services.notification_router import notify

        notify(
            db,
            "doctor_message",
            doctor_user_id=rel.doctor_id,
            # NOTIF-003: without patient_id the row, /doctor/today and the
            # inbox carry no patient identity, so the doctor's work queue
            # cannot open the conversation the notification is about.
            patient_id=rel.patient_id,
            title=current_user.full_name or "Patient",
            body=content[:180],
            reference_type="message",
            reference_id=message.id,
        )
    except Exception:
        logger.exception("[messages.my_send] notify failed message_id=%s", message.id)

    doctor = rel.doctor
    doctor_name = doctor.full_name if doctor else "Doctor"
    payload = _build_message_response(
        message, current_user, doctor_name, current_user.full_name or "Patient"
    )
    background_tasks.add_task(
        manager.broadcast_to_conversation,
        rel.id,
        {"type": "message", "data": payload},
        current_user.id,
    )
    return MessageResponse(**payload)


# A push notification never carries the file name: "MRI_left_knee.pdf" is PHI on a lock screen.
_ATTACHMENT_PUSH_LABEL = {"image": "📷 Rasm", "file": "📎 Fayl", "video": "🎬 Video"}


def _require_attachments_enabled() -> None:
    if not settings.CHAT_ATTACHMENTS_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")


def _attachment_message(
    rel: DoctorPatient,
    sender_role: str,
    sender_id: int,
    saved: SavedAttachment,
    caption: Optional[str],
) -> Message:
    return Message(
        doctor_patient_id=rel.id,
        sender_role=sender_role,
        sender_id=sender_id,
        message_type=MessageType(saved.kind),
        content=(caption or "").strip(),
        attachment_path=saved.path,
        attachment_name=saved.name,
        attachment_size=saved.size,
        attachment_mime=saved.mime,
    )


@router.post("/my/send-file", response_model=MessageResponse)
def send_file_to_doctor(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    caption: Optional[str] = Form(None, max_length=4000),
    doctor_id: Optional[int] = None,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> MessageResponse:
    """Patient sends an image, document or video to their doctor (multipart)."""
    _require_attachments_enabled()
    rel = _relation_for_patient(db, current_user, clinic_id, doctor_id)
    saved = save_attachment(file, rel.id)
    message = _attachment_message(rel, "patient", current_user.id, saved, caption)
    db.add(message)
    db.commit()
    db.refresh(message)
    try:
        from app.services.notification_router import notify

        notify(
            db,
            "doctor_message",
            doctor_user_id=rel.doctor_id,
            patient_id=rel.patient_id,
            title=current_user.full_name or "Patient",
            body=(message.content or _ATTACHMENT_PUSH_LABEL[saved.kind])[:180],
            reference_type="message",
            reference_id=message.id,
        )
    except Exception:
        logger.exception("[messages.my_send_file] notify failed message_id=%s", message.id)
    doctor = rel.doctor
    payload = _build_message_response(
        message,
        current_user,
        doctor.full_name if doctor else "Doctor",
        current_user.full_name or "Patient",
    )
    background_tasks.add_task(
        manager.broadcast_to_conversation,
        rel.id,
        {"type": "message", "data": payload},
        current_user.id,
    )
    return MessageResponse(**payload)


@router.post("/send-file", response_model=MessageResponse)
def send_file_to_patient(
    background_tasks: BackgroundTasks,
    patient_id: int = Query(...),
    file: UploadFile = File(...),
    caption: Optional[str] = Form(None, max_length=4000),
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> MessageResponse:
    """Doctor sends an image, document or video to an assigned patient (multipart)."""
    _require_attachments_enabled()
    rel = _relation_for_doctor(db, current_user.id, patient_id, clinic_id)
    saved = save_attachment(file, rel.id)
    message = _attachment_message(rel, "doctor", current_user.id, saved, caption)
    db.add(message)
    db.commit()
    db.refresh(message)
    try:
        from app.services.notification_router import notify

        notify(
            db,
            "doctor_message_to_patient",
            patient_id=patient_id,
            title=current_user.full_name or "Doctor",
            body=(message.content or _ATTACHMENT_PUSH_LABEL[saved.kind])[:180],
            reference_type="message",
            reference_id=message.id,
        )
    except Exception:
        logger.exception("[messages.send_file] notify failed message_id=%s", message.id)
    patient_user = rel.patient.user if rel.patient else None
    payload = _build_message_response(
        message,
        current_user,
        current_user.full_name or "Doctor",
        patient_user.full_name if patient_user else "Patient",
    )
    background_tasks.add_task(
        manager.broadcast_to_conversation,
        rel.id,
        {"type": "message", "data": payload},
        current_user.id,
    )
    return MessageResponse(**payload)


@router.get("/files/{message_id}", response_class=FileResponse)
def get_message_file(
    message_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Serve a chat attachment to a participant of the active assignment."""
    _require_attachments_enabled()
    not_found = HTTPException(status_code=404, detail="File not found")
    msg = (
        db.query(Message)
        .filter(
            Message.id == message_id,
            Message.is_deleted.is_(False),
            Message.attachment_path.isnot(None),
        )
        .first()
    )
    rel = msg and (
        db.query(DoctorPatient)
        .filter(
            DoctorPatient.id == msg.doctor_patient_id,
            active_assignment_filter(clinic_id=clinic_id),
        )
        .first()
    )
    if not rel:
        raise not_found
    if current_user.role == "doctor":
        # Identity FIRST: only the assigned doctor's own unverified status may
        # ever turn into a refusal here. Checking verification before identity
        # would raise ensure_verified_doctor's 403 for ANY unverified doctor,
        # including one with no relationship to this message at all -- since
        # every other refusal on this route is 404, that 403 would leak which
        # message ids are real. Caught below, never allowed to escape as 403.
        allowed = rel.doctor_id == current_user.id
        if allowed:
            try:
                ensure_verified_doctor(current_user, db)
            except HTTPException:
                allowed = False
    else:
        allowed = (
            current_user.role == "patient"
            and rel.patient is not None
            and rel.patient.user_id == current_user.id
        )
    # Resolve and CONTAIN: attachment_path is a plain basename today (the only
    # writer, save_attachment, generates uuid4().hex + extension), but the
    # column enforces nothing. An absolute or ".."-laden value from any future
    # writer (import, hand-run SQL, restored dump) must not escape the upload
    # root -- Path(root) / "/etc/passwd" silently discards `root` entirely.
    path = (upload_root() / "chat" / str(rel.id) / msg.attachment_path).resolve()
    if not allowed or not path.is_relative_to(upload_root()) or not path.is_file():
        raise not_found
    inline = (msg.attachment_mime or "").startswith(("image/", "video/"))
    return FileResponse(
        path,
        media_type=msg.attachment_mime,
        filename=msg.attachment_name,
        content_disposition_type="inline" if inline else "attachment",
        # FileResponse sets Last-Modified/ETag but no Cache-Control, so without
        # this a shared clinic browser would gladly disk-cache a PHI image or
        # PDF and serve it to the next user after logout. `_NO_STORE_PATHS` in
        # the security-headers middleware can't cover this route -- it matches
        # exact paths and this one carries `{message_id}` -- so it is set here
        # instead, on the one route that hands out cacheable PHI bodies.
        headers={"Cache-Control": "private, no-store, max-age=0, must-revalidate"},
    )


@router.get("/my/unread-count", response_model=UnreadMessageCountResponse)
def get_unread_count(
    doctor_id: Optional[int] = None,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Get unread message count."""
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        return {"unread_count": 0, "count": 0}
    rel = _get_latest_active_patient_relation(db, patient.id, clinic_id, doctor_id)
    if not rel:
        return {"unread_count": 0, "count": 0}
    count = (
        db.query(func.count(Message.id))
        .filter(
            Message.doctor_patient_id == rel.id,
            Message.sender_role == "doctor",
            Message.read_at.is_(None),
            Message.is_deleted.is_(False),
        )
        .scalar()
        or 0
    )
    return {"unread_count": count, "count": count}


# =============================================================================
# Edit / Delete
# =============================================================================


def _names_for_rel(rel: DoctorPatient) -> Tuple[str, str]:
    doctor = rel.doctor
    patient_obj = rel.patient
    patient_user = patient_obj.user if patient_obj else None
    return (
        doctor.full_name if doctor else "Doctor",
        patient_user.full_name if patient_user else "Patient",
    )


def _load_owned_message(
    db: Session, message_id: int, current_user: User, clinic_id: int
) -> Tuple[Message, DoctorPatient]:
    """Load a live message the caller authored, scoped to their clinic.

    Tenancy: messages carry no clinic_id — scope flows through
    doctor_patient_id → doctor_patient.clinic_id. Ownership: only the sender
    may edit/delete (a doctor must not edit a patient's bubble, or vice versa)."""
    msg = (
        db.query(Message)
        .filter(
            Message.id == message_id,
            Message.is_deleted.is_(False),
        )
        .first()
    )
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")
    rel = (
        db.query(DoctorPatient)
        .filter(
            DoctorPatient.id == msg.doctor_patient_id,
            DoctorPatient.clinic_id == clinic_id,
        )
        .first()
    )
    if not rel:
        raise HTTPException(status_code=404, detail="Message not found")
    if msg.sender_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the sender can modify this message")
    # Once the recipient has read it, the sender can no longer edit or delete —
    # no retracting a message that was already seen.
    if msg.read_at is not None:
        raise HTTPException(
            status_code=400,
            detail="Cannot modify a message the recipient has already read",
        )
    return msg, rel


@router.put("/{message_id}", response_model=MessageResponse)
async def edit_message(
    message_id: int,
    data: MessageEditRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Edit a text message in place (sender only)."""
    msg, rel = await db_in_thread(
        lambda: _load_owned_message(db, message_id, current_user, clinic_id)
    )

    now_utc = datetime.now(timezone.utc)
    created = msg.created_at
    if created is not None and created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    if created is not None and (now_utc - created).total_seconds() > MESSAGE_EDIT_WINDOW_SECONDS:
        raise HTTPException(status_code=400, detail="Cannot edit a message after 24 hours")

    content = data.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="Empty message")

    msg.content = content
    msg.edited_at = now_utc

    def _save_and_name():
        db.commit()
        db.refresh(msg)
        return _names_for_rel(rel)  # lazy-loads the doctor, patient and patient user

    doctor_name, patient_name = await db_in_thread(_save_and_name)
    payload = _build_message_response(msg, current_user, doctor_name, patient_name)
    await manager.broadcast_to_conversation(rel.id, {"type": "message_edited", "data": payload})
    return MessageResponse(**payload)


@router.delete("/{message_id}", response_model=StatusWithIdResponse)
async def delete_message(
    message_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Soft-delete a message (sender only). The row is retained; reads filter it out."""
    msg, rel = await db_in_thread(
        lambda: _load_owned_message(db, message_id, current_user, clinic_id)
    )
    msg.is_deleted = True
    await db_in_thread(db.commit)
    await manager.broadcast_to_conversation(
        rel.id, {"type": "message_deleted", "message_id": message_id}
    )
    return {"status": "success", "message": "Message deleted", "id": message_id}


# =============================================================================
# WebSocket Endpoint
# =============================================================================


def _get_user_from_token(token: str, db: Session) -> Optional[User]:
    """Validate JWT token and return user."""
    try:
        payload = decode_token(token)
        if not payload:
            return None
        user_id = payload.get("sub") or payload.get("user_id")
        if not user_id:
            return None
        return db.query(User).filter(User.id == int(user_id)).first()
    except Exception as e:
        logger.warning(f"Token validation failed: {e}")
        return None


def _get_doctor_patient_rel(
    db: Session,
    user: User,
    patient_id: Optional[int],
    clinic_id: int,
    doctor_id: Optional[int] = None,
) -> Optional[DoctorPatient]:
    """Get doctor-patient relationship for the user."""
    if user.role == "doctor":
        if not patient_id:
            return None
        return (
            db.query(DoctorPatient)
            .filter(
                active_assignment_filter(
                    doctor_id=user.id, patient_id=patient_id, clinic_id=clinic_id
                ),
            )
            .order_by(
                DoctorPatient.assigned_at.desc(),
                DoctorPatient.created_at.desc(),
                DoctorPatient.id.desc(),
            )
            .first()
        )
    elif user.role == "patient":
        patient = (
            db.query(Patient)
            .filter(Patient.user_id == user.id, Patient.clinic_id == clinic_id)
            .first()
        )
        if not patient:
            return None
        return _get_latest_active_patient_relation(db, patient.id, clinic_id, doctor_id)
    return None


def _msg_type_str(message_type) -> str:
    return message_type.value if hasattr(message_type, "value") else message_type


def _last_message_preview(msg: Optional[Message]) -> Optional[str]:
    """Conversation-list preview text. A caption-less attachment shows its type."""
    if not msg:
        return None
    return (msg.content or f"[{_msg_type_str(msg.message_type)}]")[:80]


def _build_message_response(
    msg: Message,
    current_user: User,
    doctor_name: str,
    patient_name: str,
) -> dict:
    is_mine = (msg.sender_role == "doctor" and current_user.role == "doctor") or (
        msg.sender_role == "patient" and current_user.role == "patient"
    )
    return {
        "id": msg.id,
        "sender_role": msg.sender_role,
        "sender_name": doctor_name if msg.sender_role == "doctor" else patient_name,
        "content": msg.content,
        "message_type": _msg_type_str(msg.message_type),
        "created_at": msg.created_at.isoformat() if msg.created_at else None,
        "read_at": msg.read_at.isoformat() if msg.read_at else None,
        "is_mine": is_mine,
        "is_deleted": bool(msg.is_deleted),
        "edited_at": msg.edited_at.isoformat() if msg.edited_at else None,
        "attachment_url": f"/api/messages/files/{msg.id}" if msg.attachment_path else None,
        "attachment_name": msg.attachment_name,
        "attachment_size": msg.attachment_size,
        "attachment_mime": msg.attachment_mime,
    }


async def _notify_on_own_session(event_type: str, **kwargs) -> None:
    """notify_async on a session of its own, closed off the loop afterwards,
    so the chat socket holds no session between events."""
    from app.services.notification_router import notify_async

    db = SessionLocal()
    try:
        await notify_async(db, event_type, **kwargs)
    finally:
        await db_in_thread(db.close)


@router.websocket("/ws")
async def websocket_chat(
    websocket: WebSocket,
    token: Optional[str] = Query(None),
    patient_id: Optional[int] = Query(None),
    doctor_id: Optional[int] = Query(None),
):
    """
    WebSocket endpoint for real-time chat.

    Connection: ws://host/api/messages/ws?token=JWT&patient_id=123

    Tenancy: clinic_id is derived from the JWT token claim. Never accept from
    the client — that would allow cross-clinic message access.

    Events (Client → Server):
        {"type": "send", "content": "Hello", "message_type": "text"}
        {"type": "mark_read", "message_ids": [1, 2, 3]}

    Events (Server → Client):
        {"type": "message", "data": {...MessageResponse}}
        {"type": "message_edited", "data": {...MessageResponse}}
        {"type": "message_deleted", "message_id": 1}
        {"type": "read_receipt", "message_ids": [1, 2, 3], "read_at": "..."}
        {"type": "error", "detail": "..."}

    `message_edited` / `message_deleted` events are broadcast by the REST
    PUT/DELETE endpoints so the other side updates live even while polling is
    disabled (frontend disables polling when WS is connected).
    """
    # Every database interaction below opens and closes its own session in the
    # threadpool (db_in_fresh_session). A socket lives for minutes and must not
    # hold a pooled connection, or an open transaction, while it waits on the
    # client or run a query on the event loop.
    connected = False
    rel = None
    user = None
    try:
        # Resolve token from Sec-WebSocket-Protocol header (log-safe) or the
        # deprecated ?token= query param (SEC-004), then accept echoing the
        # sentinel subprotocol so the handshake completes when the header was used.
        token, _ws_subprotocol = extract_ws_token(websocket, query_token=token)
        # Must accept before any close() call — WS protocol requires handshake first
        await websocket.accept(subprotocol=_ws_subprotocol)

        def _authenticate(db):
            payload, live_user = require_live_websocket_session(db, token)
            return live_user, get_token_clinic_id(payload)

        try:
            if not token:
                raise HTTPException(status_code=401, detail="Invalid token")
            user, clinic_id = await db_in_fresh_session(SessionLocal, _authenticate)
        except HTTPException:
            await websocket.close(code=4001, reason="Invalid token")
            return

        def _conversation(db):
            live_rel = _get_doctor_patient_rel(db, user, patient_id, clinic_id, doctor_id)
            if not live_rel:
                return None
            # Load everything read after the session closes.
            patient_obj = live_rel.patient
            patient_user = patient_obj.user if patient_obj else None
            return live_rel, live_rel.doctor, patient_obj, patient_user

        # Get doctor-patient relationship
        conversation = await db_in_fresh_session(SessionLocal, _conversation)
        if not conversation:
            await websocket.close(code=4002, reason="No active conversation")
            return
        rel, doctor, patient_obj, patient_user = conversation

        # Get names for responses
        doctor_name = doctor.full_name if doctor else "Doctor"
        patient_name = patient_user.full_name if patient_user else "Patient"

        # Connect + announce presence (multi-tab: only first socket triggers online)
        was_first = await manager.connect(websocket, rel.id, user.id, token, clinic_id)
        connected = True
        if was_first:
            await manager.broadcast_to_conversation(
                rel.id,
                {"type": "presence", "user_id": user.id, "online": True},
                exclude_user=user.id,
            )
        # Snapshot of who's currently online (incl. self) → joining socket only
        await manager.send_to_socket(
            websocket,
            {"type": "presence_snapshot", "online_user_ids": manager.online_user_ids(rel.id)},
            rel.id,
            user.id,
        )

        def _reauthorize(db):
            payload, live_user = require_live_websocket_session(db, token)
            live_clinic_id = get_token_clinic_id(payload)
            if live_clinic_id != clinic_id:
                raise HTTPException(status_code=403, detail="Clinic context changed")
            live_rel = _get_doctor_patient_rel(db, live_user, patient_id, clinic_id, doctor_id)
            if not live_rel or live_rel.id != rel.id:
                raise HTTPException(status_code=403, detail="Conversation access revoked")
            return live_user, live_rel

        try:
            while True:
                data = await websocket.receive_json()
                try:
                    user, rel = await db_in_fresh_session(SessionLocal, _reauthorize)
                except HTTPException as exc:
                    await websocket.close(
                        code=4403 if exc.status_code == 403 else 4001,
                        reason="Authorization expired",
                    )
                    return
                event_type = data.get("type")

                if event_type == "send":
                    content = data.get("content", "").strip()
                    # Never the client's message_type: see MessageSendRequest.
                    message_type = "text"

                    if not content:
                        await websocket.send_json({"type": "error", "detail": "Empty message"})
                        continue

                    sender_role = "doctor" if user.role == "doctor" else "patient"

                    def _save_message(db):
                        message = Message(
                            doctor_patient_id=rel.id,
                            sender_role=sender_role,
                            sender_id=user.id,
                            message_type=message_type,
                            content=content,
                        )
                        db.add(message)
                        db.commit()
                        db.refresh(message)
                        return message

                    message = await db_in_fresh_session(SessionLocal, _save_message)

                    msg_response = _build_message_response(message, user, doctor_name, patient_name)

                    await manager.broadcast_to_conversation(
                        rel.id, {"type": "message", "data": msg_response}
                    )

                    # Offline doctor→patient message: the REST send path already
                    # notifies; the WS path did not. Push only when the patient
                    # has no socket on this conversation (an online patient sees
                    # the live frame above). Async path → real device push.
                    if sender_role == "doctor" and patient_obj:
                        try:
                            patient_uid = patient_user.id if patient_user else None
                            if patient_uid and patient_uid not in manager.online_user_ids(rel.id):
                                await _notify_on_own_session(
                                    "doctor_message_to_patient",
                                    patient_id=patient_obj.id,
                                    title=doctor_name or "Doctor",
                                    body=content[:180],
                                    reference_type="message",
                                    reference_id=message.id,
                                )
                        except Exception:
                            logger.exception(
                                "[ws.chat] offline notify failed message_id=%s", message.id
                            )

                    # Offline patient→doctor message: the WS path created no
                    # notification before, so a doctor who wasn't on this
                    # conversation never learned of new patient messages until a
                    # full refresh. Mirror the REST send_to_doctor notify.
                    if sender_role == "patient" and rel.doctor_id:
                        try:
                            if rel.doctor_id not in manager.online_user_ids(rel.id):
                                await _notify_on_own_session(
                                    "doctor_message",
                                    doctor_user_id=rel.doctor_id,
                                    patient_id=patient_obj.id if patient_obj else None,
                                    title=patient_name or "Patient",
                                    body=content[:180],
                                    reference_type="message",
                                    reference_id=message.id,
                                )
                        except Exception:
                            logger.exception(
                                "[ws.chat] offline doctor notify failed message_id=%s", message.id
                            )

                elif event_type == "mark_read":
                    message_ids = data.get("message_ids", [])
                    if not message_ids:
                        continue

                    other_role = "patient" if user.role == "doctor" else "doctor"

                    def _mark_read(db):
                        # Resolve the frame's ids to messages of THIS
                        # conversation sent by the other side — one query, and
                        # the authorization for everything below.
                        authorized = (
                            db.query(Message)
                            .filter(
                                Message.id.in_(message_ids),
                                Message.doctor_patient_id == rel.id,
                                Message.sender_role == other_role,
                            )
                            .all()
                        )
                        if not authorized:
                            return []
                        # A receipt is only broadcast for what actually changed;
                        # the cascade covers every authorized id, so an already
                        # read message with a stale unread notification is
                        # repaired here too (REST paths do the same).
                        updated_ids = [m.id for m in authorized if m.read_at is None]
                        for msg in authorized:
                            msg.mark_read()
                        # Reading the chat clears the matching in-app message
                        # notifications so the bell/badge drops in step (both
                        # roles) — through the one shared helper, so the WS and
                        # REST read paths cannot drift apart again. One commit
                        # for both writes: half a transition is what no later
                        # read would ever retry.
                        mark_message_notifications_read(
                            db, user_id=user.id, message_ids=[m.id for m in authorized]
                        )
                        db.commit()
                        return updated_ids

                    updated_ids = await db_in_fresh_session(SessionLocal, _mark_read)
                    if updated_ids:
                        await manager.broadcast_to_conversation(
                            rel.id,
                            {
                                "type": "read_receipt",
                                "message_ids": updated_ids,
                                "read_at": datetime.now(timezone.utc).isoformat(),
                            },
                            exclude_user=user.id,
                        )

                elif event_type == "typing":
                    await manager.broadcast_to_conversation(
                        rel.id,
                        {"type": "typing", "user_id": user.id},
                        exclude_user=user.id,
                    )

                elif event_type == "stop_typing":
                    await manager.broadcast_to_conversation(
                        rel.id,
                        {"type": "stop_typing", "user_id": user.id},
                        exclude_user=user.id,
                    )

                elif event_type == "ping":
                    await websocket.send_json({"type": "pong"})
                else:
                    await websocket.send_json(
                        {"type": "error", "detail": f"Unknown event type: {event_type}"}
                    )

        except WebSocketDisconnect:
            pass

    finally:
        if connected and rel is not None and user is not None:
            was_last = await manager.disconnect(rel.id, user.id, websocket)
            if was_last:
                await manager.broadcast_to_conversation(
                    rel.id,
                    {"type": "presence", "user_id": user.id, "online": False},
                    exclude_user=user.id,
                )
