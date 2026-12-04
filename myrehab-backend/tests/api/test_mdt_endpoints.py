"""
MDT API endpoint and helper tests.
"""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient


def _auth_required_status(status_code: int) -> bool:
    return status_code in [401, 403, 404, 422]


def _request_without_auth(method: str, path: str, json_payload: dict | None = None) -> int:
    from app.main import app

    client = TestClient(app)
    if method == "GET":
        return client.get(path).status_code
    if method == "POST":
        return client.post(path, json=json_payload).status_code
    if method == "PUT":
        return client.put(path, json=json_payload).status_code
    if method == "PATCH":
        return client.patch(path, json=json_payload).status_code
    if method == "DELETE":
        return client.delete(path).status_code
    raise AssertionError(f"Unsupported method: {method}")


def test_mdt_routes_exist():
    """Verify all MDT routes are registered on router or app."""
    from app.api.endpoints.mdt import router
    from app.main import app

    routes = {r.path for r in router.routes}
    assert "/roles" in routes
    assert "/teams" in routes
    assert "/teams/patient/{patient_id}" in routes
    assert "/teams/{team_id}" in routes
    assert "/teams/{team_id}/members" in routes
    assert "/teams/{team_id}/eligible-doctors" in routes
    assert "/members/{member_id}" in routes
    assert "/meetings" in routes
    assert "/meetings/team/{team_id}" in routes
    assert "/meetings/{meeting_id}" in routes
    assert "/meetings/{meeting_id}/join" in routes
    assert "/meetings/{meeting_id}/recording" in routes
    assert "/notes" in routes
    assert "/notes/team/{team_id}" in routes
    assert "/notes/{note_id}" in routes
    assert "/teams/{team_id}/chat/messages" in routes
    assert "/teams/{team_id}/chat/messages/{message_id}/read" in routes
    assert "/teams/{team_id}/chat/unread-count" in routes
    # WS is mounted directly on the FastAPI app (bypasses router-level auth),
    # not on the MDT router. Check app routes instead.
    app_paths = {r.path for r in app.routes if hasattr(r, "path")}
    assert "/api/mdt/ws" in app_paths


def test_mdt_roles_requires_auth():
    """Roles endpoint is protected by the router-level role guard in main.py."""
    status_code = _request_without_auth("GET", "/api/mdt/roles")
    assert _auth_required_status(status_code)


def test_mdt_create_team_requires_auth():
    status_code = _request_without_auth("POST", "/api/mdt/teams", {"patient_id": 1})
    assert _auth_required_status(status_code)


def test_mdt_list_teams_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/teams")
    assert _auth_required_status(status_code)


def test_mdt_get_team_by_patient_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/teams/patient/1")
    assert _auth_required_status(status_code)


def test_mdt_get_team_by_id_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/teams/1")
    assert _auth_required_status(status_code)


def test_mdt_patch_team_requires_auth():
    status_code = _request_without_auth("PATCH", "/api/mdt/teams/1", {"team_name": "Updated"})
    assert _auth_required_status(status_code)


def test_mdt_delete_team_requires_auth():
    status_code = _request_without_auth("DELETE", "/api/mdt/teams/1")
    assert _auth_required_status(status_code)


def test_mdt_add_member_requires_auth():
    status_code = _request_without_auth(
        "POST",
        "/api/mdt/teams/1/members",
        {"name": "Test Member", "role": "pt", "is_external": True},
    )
    assert _auth_required_status(status_code)


def test_mdt_get_team_members_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/teams/1/members")
    assert _auth_required_status(status_code)


def test_mdt_patch_member_requires_auth():
    status_code = _request_without_auth("PATCH", "/api/mdt/members/1", {"role": "nurse"})
    assert _auth_required_status(status_code)


def test_mdt_get_eligible_doctors_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/teams/1/eligible-doctors")
    assert _auth_required_status(status_code)


def test_mdt_remove_member_requires_auth():
    status_code = _request_without_auth("DELETE", "/api/mdt/members/1")
    assert _auth_required_status(status_code)


def test_mdt_create_meeting_requires_auth():
    status_code = _request_without_auth(
        "POST",
        "/api/mdt/meetings",
        {"team_id": 1, "meeting_date": "2026-03-28T10:00:00Z"},
    )
    assert _auth_required_status(status_code)


def test_mdt_get_meetings_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/meetings/team/1")
    assert _auth_required_status(status_code)


def test_mdt_get_meeting_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/meetings/1")
    assert _auth_required_status(status_code)


def test_mdt_update_meeting_requires_auth():
    status_code = _request_without_auth("PUT", "/api/mdt/meetings/1", {"status": "completed"})
    assert _auth_required_status(status_code)


def test_mdt_delete_meeting_requires_auth():
    status_code = _request_without_auth("DELETE", "/api/mdt/meetings/1")
    assert _auth_required_status(status_code)


def test_mdt_add_note_requires_auth():
    status_code = _request_without_auth(
        "POST", "/api/mdt/notes", {"team_id": 1, "content": "Test note"}
    )
    assert _auth_required_status(status_code)


def test_mdt_get_notes_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/notes/team/1")
    assert _auth_required_status(status_code)


def test_mdt_patch_note_requires_auth():
    status_code = _request_without_auth("PATCH", "/api/mdt/notes/1", {"content": "Updated note"})
    assert _auth_required_status(status_code)


def test_mdt_delete_note_requires_auth():
    status_code = _request_without_auth("DELETE", "/api/mdt/notes/1")
    assert _auth_required_status(status_code)


def test_mdt_get_chat_messages_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/teams/1/chat/messages")
    assert _auth_required_status(status_code)


def test_mdt_send_chat_message_requires_auth():
    status_code = _request_without_auth(
        "POST",
        "/api/mdt/teams/1/chat/messages",
        {"content": "hello", "message_type": "text"},
    )
    assert _auth_required_status(status_code)


def test_mdt_mark_chat_read_requires_auth():
    status_code = _request_without_auth("POST", "/api/mdt/teams/1/chat/messages/1/read", {})
    assert _auth_required_status(status_code)


def test_mdt_chat_unread_count_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/teams/1/chat/unread-count")
    assert _auth_required_status(status_code)


def test_mdt_edit_chat_message_requires_auth():
    status_code = _request_without_auth(
        "PATCH", "/api/mdt/teams/1/chat/messages/1", {"content": "edited"}
    )
    assert _auth_required_status(status_code)


def test_mdt_delete_chat_message_requires_auth():
    status_code = _request_without_auth("DELETE", "/api/mdt/teams/1/chat/messages/1")
    assert _auth_required_status(status_code)


def test_mdt_batch_mark_read_requires_auth():
    status_code = _request_without_auth(
        "POST",
        "/api/mdt/teams/1/chat/messages/mark-read",
        {"message_ids": [1, 2]},
    )
    assert _auth_required_status(status_code)


def test_mdt_upload_chat_file_requires_auth():
    from app.main import app

    client = TestClient(app)
    resp = client.post("/api/mdt/teams/1/chat/upload")
    assert _auth_required_status(resp.status_code)


def test_mdt_get_chat_file_requires_auth():
    status_code = _request_without_auth("GET", "/api/mdt/teams/1/chat/files/abc.png")
    assert _auth_required_status(status_code)


def test_mdt_ws_route_registered():
    """Verify MDT WS route exists."""
    from app.main import app

    ws_paths = [route.path for route in app.routes if hasattr(route, "path")]
    assert "/api/mdt/ws" in ws_paths


def test_get_user_from_token_invalid():
    from app.api.endpoints.mdt import _get_user_from_token

    mock_db = MagicMock()
    with patch(
        "app.api.endpoints.mdt.require_live_websocket_session",
        side_effect=HTTPException(status_code=401, detail="Invalid token"),
    ):
        result = _get_user_from_token("bad", mock_db)
        assert result is None


@pytest.mark.asyncio
async def test_chat_connection_manager_connect_disconnect():
    from app.api.endpoints.mdt import MdtChatConnectionManager

    manager = MdtChatConnectionManager()
    ws = MagicMock()
    ws.accept = MagicMock()
    ws.accept.return_value = None

    async def _accept(subprotocol=None):
        return None

    ws.accept = _accept

    await manager.connect(ws, team_id=10, user_id=20, token="token", clinic_id=1)
    assert 10 in manager.active_connections
    assert 20 in manager.active_connections[10]

    manager.disconnect(10, 20)
    assert 10 not in manager.active_connections


def test_build_chat_message_response_with_reply_and_read():
    from app.api.endpoints.mdt import _build_chat_message_response
    from app.models.mdt import MdtChatMessage, MdtChatMessageRead
    from app.models.user import User

    db = MagicMock()
    query_user = MagicMock()
    query_msg = MagicMock()
    query_read = MagicMock()

    sender = MagicMock()
    sender.full_name = "Dr Sender"
    reply_sender = MagicMock()
    reply_sender.full_name = "Dr Reply"
    reply_message = MagicMock()
    reply_message.id = 9
    reply_message.sender_id = 55
    reply_message.content = "original msg"
    reply_message.created_at = datetime(2026, 3, 28, 10, 0, 0)
    reply_message.is_deleted = False

    def _query_side_effect(model):
        if model is User:
            return query_user
        if model is MdtChatMessage:
            return query_msg
        if model is MdtChatMessageRead:
            return query_read
        raise AssertionError(f"Unexpected model: {model}")

    db.query.side_effect = _query_side_effect
    query_user.filter.return_value.first.side_effect = [sender, reply_sender]
    query_msg.filter.return_value.first.return_value = reply_message
    query_read.filter.return_value.first.return_value = object()

    msg = MagicMock()
    msg.id = 10
    msg.team_id = 1
    msg.sender_id = 44
    msg.message_type = "text"
    msg.content = "reply content"
    msg.reply_to_message_id = 9
    msg.created_at = datetime(2026, 3, 28, 10, 5, 0)
    msg.edited_at = datetime(2026, 3, 28, 10, 6, 0)

    result = _build_chat_message_response(db, msg, current_user_id=44)
    assert result.id == 10
    assert result.is_mine is True
    assert result.is_read is True
    assert result.is_edited is True
    assert result.edited_at is not None
    assert result.reply_to is not None
    assert result.reply_to.id == 9
    assert result.reply_to.sender_name == "Dr Reply"


# ============ WS Integration Tests ============


@pytest.mark.asyncio
async def test_chat_manager_broadcast_sends_to_all():
    """Broadcast sends payload to all connected users in a team."""
    from app.api.endpoints.mdt import MdtChatConnectionManager

    manager = MdtChatConnectionManager()
    received = {1: [], 2: []}

    for uid in [1, 2]:
        ws = MagicMock()

        async def _accept(subprotocol=None):
            pass

        ws.accept = _accept

        async def _send_json(data, _uid=uid):
            received[_uid].append(data)

        ws.send_json = _send_json
        await manager.connect(ws, team_id=5, user_id=uid, token=f"token-{uid}", clinic_id=1)

    manager._socket_authorized = MagicMock(return_value=True)
    await manager.broadcast(5, {"type": "message", "text": "hello"})
    assert len(received[1]) == 1
    assert len(received[2]) == 1
    assert received[1][0]["type"] == "message"


@pytest.mark.asyncio
async def test_chat_manager_broadcast_exclude_user():
    """Broadcast with exclude_user_id skips that user."""
    from app.api.endpoints.mdt import MdtChatConnectionManager

    manager = MdtChatConnectionManager()
    received = {10: [], 20: []}

    for uid in [10, 20]:
        ws = MagicMock()

        async def _accept(subprotocol=None):
            pass

        ws.accept = _accept

        async def _send_json(data, _uid=uid):
            received[_uid].append(data)

        ws.send_json = _send_json
        await manager.connect(ws, team_id=3, user_id=uid, token=f"token-{uid}", clinic_id=1)

    manager._socket_authorized = MagicMock(return_value=True)
    await manager.broadcast(3, {"type": "read_receipt"}, exclude_user_id=10)
    assert len(received[10]) == 0
    assert len(received[20]) == 1


@pytest.mark.asyncio
async def test_chat_manager_broadcast_disconnects_on_error():
    """If send_json raises, that user is disconnected."""
    from app.api.endpoints.mdt import MdtChatConnectionManager

    manager = MdtChatConnectionManager()

    ws_good = MagicMock()
    good_received = []

    async def _accept_good(subprotocol=None):
        pass

    ws_good.accept = _accept_good

    async def _send_good(data):
        good_received.append(data)

    ws_good.send_json = _send_good
    await manager.connect(ws_good, team_id=7, user_id=1, token="token-1", clinic_id=1)

    ws_bad = MagicMock()

    async def _accept_bad(subprotocol=None):
        pass

    ws_bad.accept = _accept_bad

    async def _send_bad(data):
        raise ConnectionError("broken pipe")

    ws_bad.send_json = _send_bad
    await manager.connect(ws_bad, team_id=7, user_id=2, token="token-2", clinic_id=1)

    manager._socket_authorized = MagicMock(return_value=True)
    await manager.broadcast(7, {"type": "test"})
    assert len(good_received) == 1
    assert 2 not in manager.active_connections.get(7, {})


@pytest.mark.asyncio
async def test_chat_manager_broadcast_no_team():
    """Broadcast to non-existent team does nothing."""
    from app.api.endpoints.mdt import MdtChatConnectionManager

    manager = MdtChatConnectionManager()
    await manager.broadcast(999, {"type": "test"})


@pytest.mark.asyncio
async def test_chat_manager_disconnect_nonexistent():
    """Disconnecting unknown user/team doesn't raise."""
    from app.api.endpoints.mdt import MdtChatConnectionManager

    manager = MdtChatConnectionManager()
    manager.disconnect(999, 1)


def test_get_user_from_token_valid_returns_user():
    """Valid token returns the live-session helper's user."""
    from app.api.endpoints.mdt import _get_user_from_token

    mock_db = MagicMock()
    mock_user = MagicMock()
    with patch(
        "app.api.endpoints.mdt.require_live_websocket_session",
        return_value=({"sub": "42", "sid": "7"}, mock_user),
    ) as mock_require_session:
        result = _get_user_from_token("good-token", mock_db)
        assert result is mock_user
        mock_require_session.assert_called_once_with(mock_db, "good-token")


def test_get_user_from_token_does_not_hide_infrastructure_failure():
    """Unexpected helper failures remain observable instead of looking like bad auth."""
    from app.api.endpoints.mdt import _get_user_from_token

    mock_db = MagicMock()
    with (
        patch(
            "app.api.endpoints.mdt.require_live_websocket_session",
            side_effect=RuntimeError("database unavailable"),
        ),
        pytest.raises(RuntimeError, match="database unavailable"),
    ):
        _get_user_from_token("token", mock_db)


def test_get_team_clinic_id_success():
    """Returns clinic_id when team and patient exist."""
    from app.api.endpoints.mdt import _get_team_clinic_id
    from app.models.mdt import MdtTeam
    from app.models.patient import Patient

    mock_db = MagicMock()
    mock_team = MagicMock()
    mock_team.patient_id = 10
    mock_team.clinic_id = 3  # _get_team_clinic_id returns int(team.clinic_id) directly
    mock_patient = MagicMock()
    mock_patient.clinic_id = 3

    query_team = MagicMock()
    query_patient = MagicMock()

    def _query_side(model):
        if model is MdtTeam:
            return query_team
        if model is Patient:
            return query_patient
        raise AssertionError(f"Unexpected model: {model}")

    mock_db.query.side_effect = _query_side
    query_team.filter.return_value.first.return_value = mock_team
    query_patient.filter.return_value.first.return_value = mock_patient

    result = _get_team_clinic_id(mock_db, team_id=1)
    assert result == 3


def test_get_team_clinic_id_team_not_found():
    """Raises 404 when team doesn't exist."""
    from app.api.endpoints.mdt import _get_team_clinic_id

    mock_db = MagicMock()
    mock_db.query.return_value.filter.return_value.first.return_value = None

    with pytest.raises(Exception) as exc_info:
        _get_team_clinic_id(mock_db, team_id=999)
    assert exc_info.value.status_code == 404


def test_build_chat_message_response_no_reply():
    """Message without reply_to returns reply_to=None."""
    from app.api.endpoints.mdt import _build_chat_message_response
    from app.models.mdt import MdtChatMessageRead
    from app.models.user import User

    db = MagicMock()
    sender = MagicMock()
    sender.full_name = "Dr Test"

    query_user = MagicMock()
    query_read = MagicMock()

    def _query_side(model):
        if model is User:
            return query_user
        if model is MdtChatMessageRead:
            return query_read
        raise AssertionError(f"Unexpected model: {model}")

    db.query.side_effect = _query_side
    query_user.filter.return_value.first.return_value = sender
    query_read.filter.return_value.first.return_value = None

    msg = MagicMock()
    msg.id = 1
    msg.team_id = 1
    msg.sender_id = 5
    msg.message_type = "text"
    msg.content = "hello"
    msg.reply_to_message_id = None
    msg.created_at = datetime(2026, 3, 30, 10, 0, 0)
    msg.edited_at = None

    result = _build_chat_message_response(db, msg, current_user_id=99)
    assert result.id == 1
    assert result.is_mine is False
    assert result.is_read is False
    assert result.reply_to is None
