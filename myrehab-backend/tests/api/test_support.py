"""Tests for AI Support Chat"""

import pytest
from unittest.mock import MagicMock, AsyncMock
from datetime import datetime

from app.models.support import SupportConversation, SupportMessage
from app.services.support_service import SupportService


class TestSupportService:
    """Test SupportService functionality."""

    @pytest.fixture
    def mock_db(self):
        return MagicMock()

    @pytest.fixture
    def mock_user(self):
        user = MagicMock()
        user.id = 1
        user.role = "patient"
        user.full_name = "Test User"
        return user

    @pytest.fixture
    def mock_conversation(self):
        conv = MagicMock(spec=SupportConversation)
        conv.id = 100
        conv.user_id = 1
        conv.clinic_id = 1
        conv.status = "active"
        conv.created_at = datetime(2024, 1, 15)
        conv.updated_at = datetime(2024, 1, 15)
        return conv

    def test_get_or_create_conversation_existing(self, mock_db, mock_conversation):
        """Test getting existing conversation."""
        mock_db.query.return_value.filter.return_value.first.return_value = mock_conversation

        service = SupportService(mock_db)
        result = service.get_or_create_conversation(1, 1)

        assert result.id == 100
        assert mock_db.add.call_count == 0  # Should not create new

    def test_get_or_create_conversation_new(self, mock_db):
        """Test creating new conversation."""
        mock_db.query.return_value.filter.return_value.first.return_value = None

        new_conv = MagicMock()
        new_conv.id = 101
        mock_db.refresh = MagicMock(side_effect=lambda x: setattr(x, "id", 101))

        service = SupportService(mock_db)
        service.get_or_create_conversation(1, 1)

        assert mock_db.add.called
        assert mock_db.commit.called

    def test_add_user_message(self, mock_db, mock_conversation):
        """Test adding user message."""
        mock_db.query.return_value.get.return_value = mock_conversation

        service = SupportService(mock_db)
        service.add_user_message(100, "Hello AI")

        assert mock_db.add.called
        assert mock_db.commit.called

    def test_add_ai_message(self, mock_db, mock_conversation):
        """Test adding AI message."""
        mock_db.query.return_value.get.return_value = mock_conversation

        service = SupportService(mock_db)
        service.add_ai_message(100, "Hello user")

        assert mock_db.add.called
        assert mock_db.commit.called

    def test_resolve_conversation(self, mock_db, mock_conversation):
        """Test resolving conversation."""
        mock_db.query.return_value.get.return_value = mock_conversation

        service = SupportService(mock_db)
        result = service.resolve_conversation(100)

        assert result is True
        assert mock_conversation.status == "resolved"
        assert mock_conversation.resolved_at is not None

    def test_resolve_conversation_not_found(self, mock_db):
        """Test resolving non-existent conversation."""
        mock_db.query.return_value.get.return_value = None

        service = SupportService(mock_db)
        result = service.resolve_conversation(999)

        assert result is False

    def test_build_context_empty_history(self, mock_db, mock_conversation, mock_user):
        """Test building context with no history."""
        mock_db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = []

        service = SupportService(mock_db)
        context = service.build_context(mock_conversation, mock_user)

        assert "patient" in context
        assert "User role" in context

    def test_build_context_with_history(self, mock_db, mock_conversation, mock_user):
        """Test building context with message history."""
        msg1 = MagicMock()
        msg1.sender_role = "user"
        msg1.content = "Hello"

        msg2 = MagicMock()
        msg2.sender_role = "ai"
        msg2.content = "Hi there"

        mock_db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [
            msg2,
            msg1,
        ]

        service = SupportService(mock_db)
        context = service.build_context(mock_conversation, mock_user)

        assert "Hello" in context
        assert "Hi there" in context
        assert "User:" in context
        assert "AI:" in context

    @pytest.mark.asyncio
    async def test_get_ai_response_success(self, mock_db, mock_conversation, mock_user):
        """Test getting AI response successfully."""
        mock_db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = []

        mock_llm_router = AsyncMock()
        mock_response = MagicMock()
        mock_response.success = True
        mock_response.content = "AI response here"
        # Support replies run on the cheaper sub-task tier (generate_subtask),
        # not the Opus plan model — so the mock is on generate_subtask.
        mock_llm_router.generate_subtask = AsyncMock(return_value=mock_response)

        service = SupportService(mock_db, llm_router=mock_llm_router)
        response = await service.get_ai_response("Test question", mock_conversation, mock_user)

        assert response == "AI response here"
        assert mock_llm_router.generate_subtask.called

    @pytest.mark.asyncio
    async def test_get_ai_response_failure(self, mock_db, mock_conversation, mock_user):
        """Test handling AI response failure."""
        mock_db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = []

        mock_llm_router = AsyncMock()
        mock_response = MagicMock()
        mock_response.success = False
        mock_response.error = "LLM error"
        mock_llm_router.generate_subtask = AsyncMock(return_value=mock_response)

        service = SupportService(mock_db, llm_router=mock_llm_router)
        response = await service.get_ai_response("Test question", mock_conversation, mock_user)

        assert "trouble connecting" in response.lower()


class TestSupportEndpoints:
    """Test support HTTP endpoints."""

    def test_support_router_exists(self):
        """Verify support router is defined."""
        from app.api.endpoints.support import router

        assert router is not None

    def test_ws_endpoint_exists(self):
        """Verify WebSocket endpoint exists."""
        from app.api.endpoints.support import router

        routes = [r.path for r in router.routes]
        assert "/ws" in routes

    def test_conversations_endpoint_exists(self):
        """Verify conversations endpoint exists."""
        from app.api.endpoints.support import router

        routes = [r.path for r in router.routes]
        assert "/conversations" in routes

    def test_messages_endpoint_exists(self):
        """Verify messages endpoint exists."""
        from app.api.endpoints.support import router

        routes = [r.path for r in router.routes]
        assert "/conversation/{conversation_id}/messages" in routes

    def test_resolve_endpoint_exists(self):
        """Verify resolve endpoint exists."""
        from app.api.endpoints.support import router

        routes = [r.path for r in router.routes]
        assert "/conversation/{conversation_id}/resolve" in routes


class TestSupportModels:
    """Test support database models."""

    def test_support_conversation_model_fields(self):
        """Test SupportConversation model has required fields."""
        from app.models.support import SupportConversation

        # Check __table__ exists (SQLAlchemy model)
        assert hasattr(SupportConversation, "__table__")
        assert hasattr(SupportConversation, "__tablename__")
        assert SupportConversation.__tablename__ == "support_conversations"

    def test_support_message_model_fields(self):
        """Test SupportMessage model has required fields."""

        assert hasattr(SupportMessage, "__table__")
        assert hasattr(SupportMessage, "__tablename__")
        assert SupportMessage.__tablename__ == "support_messages"
