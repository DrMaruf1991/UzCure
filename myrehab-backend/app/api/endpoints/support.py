"""AI Support Chat API - WebSocket & REST endpoints"""

import logging
from typing import List, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, Query
from sqlalchemy.orm import Session

from app.db.database import get_db, SessionLocal
from app.schemas.responses import GenericEndpointResponse
from app.api.deps import get_current_user, get_current_clinic_id
from app.api.deps.tenant import (
    build_user_clinic_access_context,
    resolve_clinic_from_headers,
)
from app.api.deps.ws_auth import extract_ws_token
from app.core.db_thread import db_in_fresh_session
from app.core.websocket_auth import require_live_websocket_session, require_token_clinic
from app.models.user import User
from app.models.support import SupportConversation, SupportMessage
from app.schemas.support import SupportMessageResponse, SupportConversationResponse
from app.services.support_service import SupportService

logger = logging.getLogger(__name__)
router = APIRouter()


# =============================================================================
# WebSocket Support Manager
# =============================================================================


class SupportConnectionManager:
    """Manages WebSocket connections for support chat."""

    def __init__(self):
        # {conversation_id: WebSocket}
        self.active_connections: Dict[int, WebSocket] = {}

    async def connect(
        self, websocket: WebSocket, conversation_id: int, subprotocol: Optional[str] = None
    ):
        """Register support chat connection."""
        await websocket.accept(subprotocol=subprotocol)
        self.active_connections[conversation_id] = websocket
        logger.info(f"Support WS connected: conversation={conversation_id}")

    def disconnect(self, conversation_id: int):
        """Remove connection."""
        self.active_connections.pop(conversation_id, None)
        logger.info(f"Support WS disconnected: conversation={conversation_id}")

    async def send_message(self, conversation_id: int, message: dict):
        """Send message to user."""
        ws = self.active_connections.get(conversation_id)
        if ws:
            try:
                await ws.send_json(message)
            except Exception as e:
                logger.warning(f"Failed to send to conversation {conversation_id}: {e}")
                self.disconnect(conversation_id)


support_manager = SupportConnectionManager()


# =============================================================================
# WebSocket Endpoint
# =============================================================================


@router.websocket("/ws")
async def support_websocket(
    websocket: WebSocket,
    token: Optional[str] = Query(None),
):
    """
    AI Support Chat WebSocket.

    Connection: ws://host/api/support/ws?token=JWT

    The active clinic is resolved SERVER-SIDE from the connection (X-Clinic-Slug
    header / host-domain mapping / default) and the authenticated user's clinic
    access is enforced before any conversation is created. A clinic_id is never
    accepted from the client query string (that allowed cross-tenant conversation
    creation — SEC-001).

    Events (Client → Server):
        {"type": "send", "content": "How do I create a plan?"}
        {"type": "resolve"}  # Mark conversation as resolved

    Events (Server → Client):
        {"type": "message", "data": {...SupportMessageResponse}}
        {"type": "typing"}  # AI is thinking
        {"type": "error", "detail": "..."}
    """

    # Every database interaction below opens and closes its own session in the
    # threadpool (db_in_fresh_session). A socket lives for minutes and must not
    # hold a pooled connection, or an open transaction, while it waits on the
    # client or run a query on the event loop.
    def _clinic_from_headers(db):
        return resolve_clinic_from_headers(
            db,
            x_clinic_slug=websocket.headers.get("x-clinic-slug"),
            host=websocket.headers.get("host"),
        )

    try:
        # Resolve the auth token from the Sec-WebSocket-Protocol header (log-safe)
        # or the deprecated ?token= query param (SEC-004).
        token, _ws_subprotocol = extract_ws_token(websocket, query_token=token)
        # Authenticate
        try:
            if not token:
                await websocket.close(code=4001, reason="Invalid token")
                return
            payload, user = await db_in_fresh_session(
                SessionLocal, lambda db: require_live_websocket_session(db, token)
            )
        except HTTPException:
            await websocket.close(code=4001, reason="Invalid token")
            return

        # Resolve the active clinic SERVER-SIDE (never from a client query param)
        # and enforce that this authenticated user actually has access to it.
        # Mirrors the HTTP support route's get_current_clinic_id + access context.
        try:
            clinic = await db_in_fresh_session(SessionLocal, _clinic_from_headers)
        except HTTPException:
            await websocket.close(code=4002, reason="Clinic context could not be resolved")
            return

        def _enter_clinic(db):
            build_user_clinic_access_context(db, user, clinic, require_access=True)
            # Get or create conversation (clinic_id is now server-authoritative)
            return SupportService(db).get_or_create_conversation(user.id, clinic.id)

        try:
            require_token_clinic(payload, clinic.id)
            conversation = await db_in_fresh_session(SessionLocal, _enter_clinic)
        except HTTPException:
            # User has no enrollment/membership in the resolved clinic.
            await websocket.close(code=4403, reason="Clinic access denied")
            return

        clinic_id = clinic.id

        # Connect WebSocket
        await support_manager.connect(websocket, conversation.id, subprotocol=_ws_subprotocol)

        def _reauthorize(db):
            live_payload, live_user = require_live_websocket_session(db, token)
            live_clinic = _clinic_from_headers(db)
            require_token_clinic(live_payload, live_clinic.id)
            build_user_clinic_access_context(db, live_user, live_clinic, require_access=True)
            if live_clinic.id != clinic_id:
                raise HTTPException(status_code=403, detail="Clinic context changed")
            return live_user

        try:
            while True:
                # Receive message from client
                data = await websocket.receive_json()
                try:
                    user = await db_in_fresh_session(SessionLocal, _reauthorize)
                except HTTPException as exc:
                    await websocket.close(
                        code=4403 if exc.status_code == 403 else 4001,
                        reason="Authorization expired",
                    )
                    return
                event_type = data.get("type")

                if event_type == "send":
                    content = data.get("content", "").strip()
                    if not content:
                        await websocket.send_json(
                            {"type": "error", "detail": "Message content cannot be empty"}
                        )
                        continue

                    # Save user message
                    await db_in_fresh_session(
                        SessionLocal,
                        lambda db: SupportService(db).add_user_message(conversation.id, content),
                    )

                    # Send typing indicator
                    await websocket.send_json({"type": "typing"})

                    # Get AI response. A session-less service works only while no
                    # llm_router is passed: with one, get_ai_response calls
                    # build_context, which queries self.db (None here) outside its try.
                    ai_response = await SupportService(None).get_ai_response(
                        content, conversation, user
                    )

                    # Save AI message
                    ai_msg = await db_in_fresh_session(
                        SessionLocal,
                        lambda db: SupportService(db).add_ai_message(conversation.id, ai_response),
                    )

                    # Send AI response
                    await websocket.send_json(
                        {
                            "type": "message",
                            "data": {
                                "id": ai_msg.id,
                                "sender_role": "ai",
                                "content": ai_msg.content,
                                "created_at": ai_msg.created_at.isoformat(),
                            },
                        }
                    )

                elif event_type == "resolve":
                    # Mark conversation as resolved
                    await db_in_fresh_session(
                        SessionLocal,
                        lambda db: SupportService(db).resolve_conversation(conversation.id),
                    )
                    await websocket.send_json(
                        {"type": "resolved", "detail": "Conversation marked as resolved"}
                    )

                else:
                    await websocket.send_json(
                        {"type": "error", "detail": f"Unknown event type: {event_type}"}
                    )

        except WebSocketDisconnect:
            logger.info(f"Support WS disconnected: conversation={conversation.id}")
        except Exception:
            logger.exception("Support WS infrastructure failure")
            try:
                await websocket.close(code=1011, reason="Internal server error")
            except Exception:
                pass
            raise

    finally:
        if "conversation" in locals():
            support_manager.disconnect(conversation.id)


# =============================================================================
# HTTP Endpoints
# =============================================================================


@router.get("/conversations", response_model=List[SupportConversationResponse])
def list_support_conversations(
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    """List the support conversations this caller may see.

    For a patient that is their own. For clinic staff it is the clinic's queue --
    without which a report routed here has no reader but the person who filed it.
    """
    support_service = SupportService(db)
    conversations = support_service.conversations_visible_to(current_user, clinic_id).all()

    result = []
    for conv in conversations:
        msg_count = (
            db.query(SupportMessage).filter(SupportMessage.conversation_id == conv.id).count()
        )

        last_msg = (
            db.query(SupportMessage)
            .filter(SupportMessage.conversation_id == conv.id)
            .order_by(SupportMessage.created_at.desc())
            .first()
        )

        result.append(
            SupportConversationResponse(
                id=conv.id,
                user_id=conv.user_id,
                status=conv.status,
                message_count=msg_count,
                last_message_at=last_msg.created_at if last_msg else None,
                created_at=conv.created_at,
                resolved_at=conv.resolved_at,
            )
        )

    return result


@router.get("/conversation/{conversation_id}/messages", response_model=List[SupportMessageResponse])
def get_conversation_messages(
    conversation_id: int,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    """Get messages from a support conversation."""
    # Whoever may see it in the list may read it here: one rule, not two. This
    # route used to match on user_id ALONE, with no clinic predicate -- safe only
    # for as long as every route was scoped to a single user, which is the thing
    # being changed.
    conversation = (
        SupportService(db)
        .conversations_visible_to(current_user, clinic_id)
        .filter(SupportConversation.id == conversation_id)
        .first()
    )

    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")

    messages = (
        db.query(SupportMessage)
        .filter(SupportMessage.conversation_id == conversation_id)
        .order_by(SupportMessage.created_at.desc())
        .limit(limit)
        .all()
    )

    return [
        SupportMessageResponse(
            id=m.id, sender_role=m.sender_role, content=m.content, created_at=m.created_at
        )
        for m in reversed(messages)
    ]


@router.post("/conversation/{conversation_id}/resolve", response_model=GenericEndpointResponse)
def resolve_conversation(
    conversation_id: int,
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
):
    """Mark conversation as resolved.

    Staff can close what they have answered; receiving a report means being able
    to finish it, not only to look at it.
    """
    conversation = (
        SupportService(db)
        .conversations_visible_to(current_user, clinic_id)
        .filter(SupportConversation.id == conversation_id)
        .first()
    )

    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")

    support_service = SupportService(db)
    success = support_service.resolve_conversation(conversation_id)

    return {"status": "resolved" if success else "error"}
