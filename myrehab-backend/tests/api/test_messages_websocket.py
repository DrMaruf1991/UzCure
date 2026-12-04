"""
WebSocket Messaging Tests
Tests for /api/messages/ws WebSocket endpoint
"""

import pytest
from datetime import datetime
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient


class TestWebSocketMessaging:
    """Test WebSocket chat functionality."""

    @pytest.fixture
    def mock_db(self):
        """Mock database session."""
        return MagicMock()

    @pytest.fixture
    def mock_user_doctor(self):
        """Mock doctor user."""
        user = MagicMock()
        user.id = 1
        user.role = "doctor"
        user.full_name = "Dr. Test"
        return user

    @pytest.fixture
    def mock_user_patient(self):
        """Mock patient user."""
        user = MagicMock()
        user.id = 2
        user.role = "patient"
        user.full_name = "Patient Test"
        return user

    @pytest.fixture
    def mock_doctor_patient_rel(self):
        """Mock doctor-patient relationship."""
        rel = MagicMock()
        rel.id = 100
        rel.doctor_id = 1
        rel.patient_id = 10
        rel.clinic_id = 1
        rel.status = "active"

        # Mock doctor
        rel.doctor = MagicMock()
        rel.doctor.full_name = "Dr. Test"

        # Mock patient
        rel.patient = MagicMock()
        rel.patient.user = MagicMock()
        rel.patient.user.full_name = "Patient Test"

        return rel

    @pytest.mark.asyncio
    async def test_connection_manager_connect_disconnect(self):
        """Test ConnectionManager connect and disconnect."""
        from app.api.endpoints.messages import ConnectionManager

        manager = ConnectionManager()

        # Initially empty
        assert len(manager.active_connections) == 0

        # Simulate connection tracking (without actual WebSocket).
        # active_connections structure: {doctor_patient_id: {user_id: set[WebSocket]}}
        doctor_patient_id = 100
        user_id = 1

        mock_ws = MagicMock()
        manager.active_connections[doctor_patient_id] = {user_id: {mock_ws}}
        assert doctor_patient_id in manager.active_connections
        assert user_id in manager.active_connections[doctor_patient_id]

        # disconnect() is async and removes the specific socket; when the last
        # socket for a user is gone, the whole conversation entry is cleaned up.
        await manager.disconnect(doctor_patient_id, user_id, mock_ws)
        assert doctor_patient_id not in manager.active_connections

    @pytest.mark.asyncio
    async def test_connection_manager_multiple_users(self):
        """Test ConnectionManager with multiple users in same conversation."""
        from app.api.endpoints.messages import ConnectionManager

        manager = ConnectionManager()
        doctor_patient_id = 100

        ws1 = MagicMock()
        ws2 = MagicMock()

        # active_connections: {doctor_patient_id: {user_id: set[WebSocket]}}
        manager.active_connections[doctor_patient_id] = {
            1: {ws1},  # doctor
            2: {ws2},  # patient
        }

        assert len(manager.active_connections[doctor_patient_id]) == 2

        # Disconnect user 1 — conversation stays (user 2 still connected)
        await manager.disconnect(doctor_patient_id, 1, ws1)
        assert len(manager.active_connections[doctor_patient_id]) == 1
        assert 2 in manager.active_connections[doctor_patient_id]

        # Disconnect last user — conversation entry is removed
        await manager.disconnect(doctor_patient_id, 2, ws2)
        assert doctor_patient_id not in manager.active_connections

    def test_build_message_response(self, mock_user_doctor):
        """Test _build_message_response helper."""
        from app.api.endpoints.messages import _build_message_response
        from datetime import datetime

        # Mock message
        msg = MagicMock()
        msg.id = 1
        msg.sender_role = "doctor"
        msg.content = "Hello patient"
        msg.message_type = MagicMock()
        msg.message_type.value = "text"
        msg.created_at = datetime(2024, 1, 15, 10, 30, 0)
        msg.read_at = None

        result = _build_message_response(
            msg=msg,
            current_user=mock_user_doctor,
            doctor_name="Dr. Test",
            patient_name="Patient Test",
        )

        assert result["id"] == 1
        assert result["sender_role"] == "doctor"
        assert result["sender_name"] == "Dr. Test"
        assert result["content"] == "Hello patient"
        assert result["message_type"] == "text"
        assert result["is_mine"] is True  # doctor sent, doctor viewing
        assert result["read_at"] is None

    def test_build_message_response_patient_view(self, mock_user_patient):
        """Test _build_message_response from patient perspective."""
        from app.api.endpoints.messages import _build_message_response
        from datetime import datetime

        msg = MagicMock()
        msg.id = 2
        msg.sender_role = "doctor"
        msg.content = "Hello from doctor"
        msg.message_type = "text"
        msg.created_at = datetime(2024, 1, 15, 10, 30, 0)
        msg.read_at = datetime(2024, 1, 15, 10, 31, 0)

        result = _build_message_response(
            msg=msg,
            current_user=mock_user_patient,
            doctor_name="Dr. Test",
            patient_name="Patient Test",
        )

        assert result["sender_name"] == "Dr. Test"
        assert result["is_mine"] is False  # doctor sent, patient viewing
        assert result["read_at"] is not None

    @pytest.mark.asyncio
    async def test_broadcast_to_conversation(self):
        """Test broadcasting message to conversation participants."""
        from app.api.endpoints.messages import ConnectionManager

        manager = ConnectionManager()
        doctor_patient_id = 100

        # Create mock websockets
        from unittest.mock import AsyncMock

        ws1 = MagicMock()
        ws2 = MagicMock()
        ws1.send_json = AsyncMock()
        ws2.send_json = AsyncMock()
        manager.active_connections[doctor_patient_id] = {1: {ws1}, 2: {ws2}}
        manager._socket_authorized = MagicMock(return_value=True)

        # Broadcast
        await manager.broadcast_to_conversation(
            doctor_patient_id,
            {"type": "message", "data": {"id": 1}},
            exclude_user=1,  # Exclude user 1
        )

        ws1.send_json.assert_not_awaited()
        ws2.send_json.assert_awaited_once()

    def test_get_user_from_token_invalid(self):
        """Test _get_user_from_token with invalid token."""
        from app.api.endpoints.messages import _get_user_from_token

        mock_db = MagicMock()

        # Invalid token should return None
        with patch("app.api.endpoints.messages.decode_token") as mock_decode:
            mock_decode.side_effect = Exception("Invalid token")
            result = _get_user_from_token("invalid_token", mock_db)
            assert result is None

    def test_get_doctor_patient_rel_doctor(
        self, mock_db, mock_user_doctor, mock_doctor_patient_rel
    ):
        """Test _get_doctor_patient_rel for doctor user."""
        from app.api.endpoints.messages import _get_doctor_patient_rel

        mock_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = (
            mock_doctor_patient_rel
        )

        result = _get_doctor_patient_rel(
            db=mock_db, user=mock_user_doctor, patient_id=10, clinic_id=1
        )

        assert result is not None
        assert result.id == 100

    def test_get_doctor_patient_rel_doctor_no_patient_id(self, mock_db, mock_user_doctor):
        """Test _get_doctor_patient_rel for doctor without patient_id."""
        from app.api.endpoints.messages import _get_doctor_patient_rel

        result = _get_doctor_patient_rel(
            db=mock_db, user=mock_user_doctor, patient_id=None, clinic_id=1
        )

        assert result is None


class TestHTTPEndpointsRemaining:
    """Test that HTTP GET endpoints still work."""

    def test_conversations_endpoint_exists(self):
        """Verify /conversations GET endpoint exists."""
        from app.api.endpoints.messages import router

        routes = [r.path for r in router.routes]
        assert "/conversations" in routes

    def test_patient_messages_endpoint_exists(self):
        """Verify /patient/{patient_id} GET endpoint exists."""
        from app.api.endpoints.messages import router

        routes = [r.path for r in router.routes]
        assert "/patient/{patient_id}" in routes

    def test_my_messages_endpoint_exists(self):
        """Verify /my GET endpoint exists."""
        from app.api.endpoints.messages import router

        routes = [r.path for r in router.routes]
        assert "/my" in routes

    def test_unread_count_endpoint_exists(self):
        """Verify /my/unread-count GET endpoint exists."""
        from app.api.endpoints.messages import router

        routes = [r.path for r in router.routes]
        assert "/my/unread-count" in routes

    def test_ws_endpoint_exists(self):
        """Verify /ws WebSocket endpoint exists."""
        from app.api.endpoints.messages import router

        routes = [r.path for r in router.routes]
        assert "/ws" in routes

    def test_send_endpoints_exist(self):
        """Verify POST /send and /my/send endpoints exist."""
        from app.api.endpoints.messages import router

        post_routes = {
            r.path for r in router.routes if hasattr(r, "methods") and "POST" in r.methods
        }
        assert "/send" in post_routes
        assert "/my/send" in post_routes


class TestWebSocketIntegration:
    """Integration tests for WebSocket endpoint existence and routing."""

    def test_ws_route_registered(self):
        """Verify WebSocket route is registered in app."""
        from app.main import app

        ws_routes = [r for r in app.routes if hasattr(r, "path") and "/ws" in r.path]
        assert len(ws_routes) > 0, "WebSocket route should be registered"

    def test_ws_route_path_correct(self):
        """Verify WebSocket endpoint has correct full path."""
        from app.main import app

        # Find the messaging WS route
        for route in app.routes:
            if hasattr(route, "routes"):  # APIRouter mounted
                for subroute in route.routes:
                    if hasattr(subroute, "path") and subroute.path == "/ws":
                        # Found it
                        return

        # Check in messages router directly
        from app.api.endpoints.messages import router

        ws_route = next((r for r in router.routes if r.path == "/ws"), None)
        assert ws_route is not None, "WS route should exist in messages router"

    def test_get_user_from_token_valid(self):
        """Test _get_user_from_token with valid token."""
        from app.api.endpoints.messages import _get_user_from_token

        mock_user = MagicMock()
        mock_user.id = 1

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = mock_user

        with patch("app.api.endpoints.messages.decode_token") as mock_decode:
            mock_decode.return_value = {"sub": "1"}
            result = _get_user_from_token("valid_token", mock_db)
            assert result is not None
            assert result.id == 1

    def test_build_message_response_handles_string_message_type(self):
        """Test _build_message_response handles message_type as string."""
        from app.api.endpoints.messages import _build_message_response

        msg = MagicMock()
        msg.id = 1
        msg.sender_role = "doctor"
        msg.content = "Test"
        msg.message_type = "text"  # String, not enum
        msg.created_at = datetime(2024, 1, 15, 10, 30, 0)
        msg.read_at = None

        mock_user = MagicMock()
        mock_user.role = "doctor"

        result = _build_message_response(msg, mock_user, "Dr. Test", "Patient Test")
        assert result["message_type"] == "text"

    def test_manager_send_to_socket(self):
        """Test ConnectionManager.send_to_socket method (replaces send_to_user)."""
        from app.api.endpoints.messages import ConnectionManager

        manager = ConnectionManager()
        manager._socket_authorized = MagicMock(return_value=True)

        # A socket whose send_json raises — send_to_socket should not propagate.
        ws = MagicMock()

        import asyncio

        async def failing_send_json(data):
            raise RuntimeError("socket closed")

        ws.send_json = failing_send_json

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(manager.send_to_socket(ws, {"type": "test"}, 100, 1))
        finally:
            loop.close()

    def test_manager_broadcast_empty(self):
        """Test ConnectionManager.broadcast_to_conversation with no connections."""
        from app.api.endpoints.messages import ConnectionManager

        manager = ConnectionManager()

        import asyncio

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            # Should not raise with no connections
            loop.run_until_complete(manager.broadcast_to_conversation(100, {"type": "test"}))
        finally:
            loop.close()

    def test_http_conversations_endpoint_requires_auth(self):
        """Test /conversations endpoint requires authentication."""
        from app.main import app

        client = TestClient(app)
        response = client.get("/api/messages/conversations")
        # Should return 401/403 without auth
        assert response.status_code in [401, 403, 422]

    def test_http_my_endpoint_requires_auth(self):
        """Test /my endpoint requires authentication."""
        from app.main import app

        client = TestClient(app)
        response = client.get("/api/messages/my")
        assert response.status_code in [401, 403, 422]

    def test_http_unread_count_requires_auth(self):
        """Test /my/unread-count endpoint requires authentication."""
        from app.main import app

        client = TestClient(app)
        response = client.get("/api/messages/my/unread-count")
        assert response.status_code in [401, 403, 422]

    def test_http_send_to_patient_requires_auth(self):
        """Test /send endpoint requires authentication."""
        from app.main import app

        client = TestClient(app)
        response = client.post(
            "/api/messages/send?patient_id=1",
            json={"content": "hello", "message_type": "text"},
        )
        assert response.status_code in [401, 403, 422]

    def test_http_send_to_doctor_requires_auth(self):
        """Test /my/send endpoint requires authentication."""
        from app.main import app

        client = TestClient(app)
        response = client.post(
            "/api/messages/my/send",
            json={"content": "hello", "message_type": "text"},
        )
        assert response.status_code in [401, 403, 422]


def test_message_send_request_accepts_only_text():
    """Clients send text. ALERT / SYSTEM / PLAN_UPDATE are server-authored types;
    a patient must not be able to post a message dressed as one."""
    from pydantic import ValidationError

    from app.api.endpoints.messages import MessageSendRequest

    assert MessageSendRequest(content="hi").message_type == "text"
    for forged in ("system", "alert", "plan_update", "announcement", "image"):
        with pytest.raises(ValidationError):
            MessageSendRequest(content="hi", message_type=forged)
