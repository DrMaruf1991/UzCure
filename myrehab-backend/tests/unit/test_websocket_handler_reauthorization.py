import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, WebSocketDisconnect

from app.api.endpoints import mdt, messages, support


class _Socket:
    def __init__(self):
        self.headers = {}
        self.accept = AsyncMock()
        self.close = AsyncMock()
        self.send_json = AsyncMock()

    async def receive_json(self):
        return {"type": "send", "content": "must never persist"}


def _distinct_sessions():
    """A SessionLocal stand-in that hands out a new MagicMock per call, so every
    session's close is counted on its own."""
    sessions = []

    def open_session():
        sessions.append(MagicMock())
        return sessions[-1]

    return sessions, open_session


def _each_closed_once(sessions, opened):
    assert len(sessions) == opened, f"the handler opened {len(sessions)} sessions"
    assert [session.close.call_count for session in sessions] == [1] * opened


def _open_sessions_at_each_receive(socket, sessions):
    """Handlers open one session per database interaction (P2-T15). Record how
    many are still open each time the handler waits on its client."""
    receive = socket.receive_json
    open_counts = []

    async def receive_json():
        open_counts.append(sum(not session.close.called for session in sessions))
        return await receive()

    socket.receive_json = receive_json
    return open_counts


def _user():
    return SimpleNamespace(id=11, role="doctor", full_name="Doctor", is_active=True)


def _relationship():
    doctor = SimpleNamespace(full_name="Doctor")
    patient_user = SimpleNamespace(id=22, full_name="Patient")
    patient = SimpleNamespace(id=33, user=patient_user)
    return SimpleNamespace(id=44, doctor_id=11, doctor=doctor, patient=patient)


@pytest.mark.asyncio
async def test_messages_initial_auth_failure_uses_websocket_close_protocol():
    socket = _Socket()
    db = MagicMock()
    with (
        patch.object(messages, "SessionLocal", return_value=db),
        patch.object(messages, "extract_ws_token", return_value=("bad", None)),
        patch.object(
            messages,
            "require_live_websocket_session",
            side_effect=HTTPException(status_code=401, detail="Invalid token"),
        ),
    ):
        await messages.websocket_chat(socket, token="bad", patient_id=33)

    socket.close.assert_awaited_once_with(code=4001, reason="Invalid token")
    db.close.assert_called_once()


@pytest.mark.asyncio
async def test_messages_revocation_closes_cleans_up_and_prevents_mutation():
    socket = _Socket()
    sessions, open_session = _distinct_sessions()
    user = _user()
    rel = _relationship()
    fake_manager = SimpleNamespace(
        connect=AsyncMock(return_value=True),
        disconnect=AsyncMock(return_value=True),
        broadcast_to_conversation=AsyncMock(),
        send_to_socket=AsyncMock(),
        online_user_ids=MagicMock(return_value=[]),
    )
    with (
        patch.object(messages, "SessionLocal", side_effect=open_session),
        patch.object(messages, "extract_ws_token", return_value=("token", None)),
        patch.object(
            messages,
            "require_live_websocket_session",
            side_effect=[
                ({"current_clinic_id": 7}, user),
                HTTPException(status_code=401, detail="revoked"),
            ],
        ),
        patch.object(messages, "_get_doctor_patient_rel", return_value=rel),
        patch.object(messages, "manager", fake_manager),
    ):
        open_at_receive = _open_sessions_at_each_receive(socket, sessions)
        await messages.websocket_chat(socket, token="token", patient_id=33)

    assert not any(session.add.called for session in sessions)
    socket.close.assert_awaited_once_with(code=4001, reason="Authorization expired")
    fake_manager.disconnect.assert_awaited_once_with(rel.id, user.id, socket)
    assert open_at_receive == [0], "a session was held open while waiting on the client"
    _each_closed_once(sessions, opened=3)  # authenticate, conversation, reauthorize


@pytest.mark.asyncio
async def test_messages_infrastructure_auth_failure_remains_observable():
    socket = _Socket()
    db = MagicMock()
    with (
        patch.object(messages, "SessionLocal", return_value=db),
        patch.object(messages, "extract_ws_token", return_value=("token", None)),
        patch.object(
            messages,
            "require_live_websocket_session",
            side_effect=RuntimeError("database unavailable"),
        ),
        pytest.raises(RuntimeError, match="database unavailable"),
    ):
        await messages.websocket_chat(socket, token="token", patient_id=33)
    db.close.assert_called_once()


@pytest.mark.asyncio
async def test_mdt_revocation_closes_and_prevents_mutation():
    socket = _Socket()
    sessions, open_session = _distinct_sessions()
    user = _user()
    fake_manager = SimpleNamespace(
        connect=AsyncMock(),
        disconnect=MagicMock(),
        broadcast=AsyncMock(),
    )
    with (
        patch.object(mdt, "SessionLocal", side_effect=open_session),
        patch.object(mdt, "extract_ws_token", return_value=("token", None)),
        patch.object(
            mdt,
            "require_live_websocket_session",
            side_effect=[
                ({"current_clinic_id": 7}, user),
                HTTPException(status_code=401, detail="revoked"),
            ],
        ),
        patch.object(mdt, "_get_team_clinic_id", return_value=7),
        patch.object(mdt, "_verify_mdt_access"),
        patch.object(mdt, "chat_manager", fake_manager),
    ):
        open_at_receive = _open_sessions_at_each_receive(socket, sessions)
        await mdt.mdt_chat_websocket(socket, token="token", team_id=55)

    assert not any(session.add.called for session in sessions)
    socket.close.assert_awaited_once_with(code=4001, reason="Authorization expired")
    fake_manager.disconnect.assert_called_with(55, user.id, socket)
    assert open_at_receive == [0], "a session was held open while waiting on the client"
    _each_closed_once(sessions, opened=3)  # authenticate, team clinic, reauthorize


@pytest.mark.asyncio
async def test_mdt_stale_handler_cannot_remove_replacement_socket():
    manager = mdt.MdtChatConnectionManager()
    old_socket = _Socket()
    new_socket = _Socket()

    await manager.connect(old_socket, 55, 11, "old-token", 7)

    def stale_handler_cleanup(*_args, **_kwargs):
        manager.disconnect(55, 11, old_socket)

    old_socket.close.side_effect = stale_handler_cleanup
    await manager.connect(new_socket, 55, 11, "new-token", 7)

    assert manager.active_connections[55][11] is new_socket
    assert manager._socket_auth[new_socket] == ("new-token", 7)
    assert old_socket not in manager._socket_auth


@pytest.mark.asyncio
async def test_mdt_replacement_survives_old_socket_close_failure():
    manager = mdt.MdtChatConnectionManager()
    old_socket = _Socket()
    new_socket = _Socket()

    await manager.connect(old_socket, 55, 11, "old-token", 7)
    old_socket.close.side_effect = RuntimeError("close failed")
    await manager.connect(new_socket, 55, 11, "new-token", 7)

    assert manager.active_connections[55][11] is new_socket
    assert manager._socket_auth == {new_socket: ("new-token", 7)}


@pytest.mark.asyncio
async def test_mdt_token_clinic_mismatch_rejected_before_connect():
    socket = _Socket()
    sessions, open_session = _distinct_sessions()
    user = _user()
    fake_manager = SimpleNamespace(
        connect=AsyncMock(),
        disconnect=MagicMock(),
        broadcast=AsyncMock(),
    )
    with (
        patch.object(mdt, "SessionLocal", side_effect=open_session),
        patch.object(mdt, "extract_ws_token", return_value=("token", None)),
        patch.object(
            mdt,
            "require_live_websocket_session",
            return_value=({"current_clinic_id": 7}, user),
        ),
        patch.object(mdt, "_get_team_clinic_id", return_value=8),
        patch.object(mdt, "_verify_mdt_access"),
        patch.object(mdt, "chat_manager", fake_manager),
    ):
        await mdt.mdt_chat_websocket(socket, token="token", team_id=55)

    socket.close.assert_awaited_once_with(code=4001, reason="Access denied")
    fake_manager.connect.assert_not_awaited()
    assert not any(session.add.called for session in sessions)
    _each_closed_once(sessions, opened=2)  # authenticate, team clinic


@pytest.mark.asyncio
async def test_revoked_messages_recipient_receives_no_phi_and_is_removed():
    socket = _Socket()
    manager = messages.ConnectionManager()
    manager.active_connections = {44: {11: {socket}}}
    manager._socket_auth[socket] = ("revoked-token", 7)
    db = MagicMock()
    with (
        patch.object(messages, "SessionLocal", return_value=db),
        patch.object(
            messages,
            "require_live_websocket_session",
            side_effect=HTTPException(status_code=401, detail="revoked"),
        ),
    ):
        await manager.broadcast_to_conversation(44, {"type": "message", "data": {"phi": True}})

    socket.send_json.assert_not_awaited()
    socket.close.assert_awaited_once_with(code=4403, reason="Authorization expired")
    assert manager.active_connections == {}
    assert manager._socket_auth == {}


@pytest.mark.asyncio
async def test_revoked_mdt_recipient_receives_no_phi_and_is_removed():
    socket = _Socket()
    manager = mdt.MdtChatConnectionManager()
    manager.active_connections = {55: {11: socket}}
    manager._socket_auth[socket] = ("revoked-token", 7)
    db = MagicMock()
    with (
        patch.object(mdt, "SessionLocal", return_value=db),
        patch.object(
            mdt,
            "require_live_websocket_session",
            side_effect=HTTPException(status_code=401, detail="revoked"),
        ),
    ):
        await manager.broadcast(55, {"type": "message", "data": {"phi": True}})

    socket.send_json.assert_not_awaited()
    socket.close.assert_awaited_once_with(code=4403, reason="Authorization expired")
    assert manager.active_connections == {}
    assert manager._socket_auth == {}


@pytest.mark.asyncio
async def test_an_mdt_message_frame_survives_json_and_reaches_a_live_recipient():
    """Starlette's send_json runs json.dumps. A datetime in the frame raised
    inside broadcast, whose except then dropped the recipient: no MDT message
    ever arrived live."""
    frames = []

    async def send_json(payload):  # what starlette.websockets.WebSocket.send_json does
        frames.append(json.loads(json.dumps(payload, separators=(",", ":"), ensure_ascii=False)))

    sender, recipient = _Socket(), _Socket()
    sender.receive_json = AsyncMock(
        side_effect=[{"type": "send", "content": "hello"}, WebSocketDisconnect()]
    )
    recipient.send_json = send_json
    peer = SimpleNamespace(id=12, role="doctor", full_name="Peer", is_active=True)
    users = {"token": _user(), "peer-token": peer}
    manager = mdt.MdtChatConnectionManager()
    manager.active_connections = {55: {peer.id: recipient}}
    manager._socket_auth[recipient] = ("peer-token", 7)
    stored = mdt.MdtChatMessageResponse(
        id=1,
        team_id=55,
        sender_id=11,
        sender_name="Doctor",
        message_type="text",
        content="hello",
        reply_to_message_id=None,
        created_at=datetime.now(timezone.utc),
        is_mine=True,
        is_read=True,
    )
    sessions, open_session = _distinct_sessions()
    with (
        patch.object(mdt, "SessionLocal", side_effect=open_session),
        patch.object(mdt, "extract_ws_token", return_value=("token", None)),
        patch.object(
            mdt,
            "require_live_websocket_session",
            side_effect=lambda db, token: ({"current_clinic_id": 7}, users[token]),
        ),
        patch.object(mdt, "_get_team_clinic_id", return_value=7),
        patch.object(mdt, "_verify_mdt_access"),
        patch.object(mdt, "_build_chat_message_response", return_value=stored),
        patch.object(mdt, "chat_manager", manager),
    ):
        await mdt.mdt_chat_websocket(sender, token="token", team_id=55)

    assert [frame["type"] for frame in frames] == ["message"]
    assert frames[0]["data"]["content"] == "hello"
    assert frames[0]["data"]["created_at"] == stored.created_at.isoformat().replace("+00:00", "Z")
    assert manager.active_connections == {55: {peer.id: recipient}}, "the recipient was dropped"
    # authenticate, team clinic, reauthorize, store; then one per recipient re-authorized
    _each_closed_once(sessions, opened=6)


@pytest.mark.asyncio
async def test_support_per_event_infrastructure_failure_remains_observable():
    socket = _Socket()
    sessions, open_session = _distinct_sessions()
    user = _user()
    clinic = SimpleNamespace(id=7)
    conversation = SimpleNamespace(id=88)
    service = MagicMock()
    service.get_or_create_conversation.return_value = conversation
    fake_manager = SimpleNamespace(connect=AsyncMock(), disconnect=MagicMock())
    with (
        patch.object(support, "SessionLocal", side_effect=open_session),
        patch.object(support, "extract_ws_token", return_value=("token", None)),
        patch.object(
            support,
            "require_live_websocket_session",
            side_effect=[
                ({"current_clinic_id": 7}, user),
                RuntimeError("database unavailable"),
            ],
        ),
        patch.object(support, "resolve_clinic_from_headers", return_value=clinic),
        patch.object(support, "build_user_clinic_access_context"),
        patch.object(support, "SupportService", return_value=service),
        patch.object(support, "support_manager", fake_manager),
        pytest.raises(RuntimeError, match="database unavailable"),
    ):
        open_at_receive = _open_sessions_at_each_receive(socket, sessions)
        await support.support_websocket(socket, token="token")

    service.add_user_message.assert_not_called()
    socket.close.assert_awaited_once_with(code=1011, reason="Internal server error")
    fake_manager.disconnect.assert_called_once_with(conversation.id)
    assert open_at_receive == [0], "a session was held open while waiting on the client"
    _each_closed_once(sessions, opened=4)  # authenticate, clinic, enter clinic, reauthorize
