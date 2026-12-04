"""Support Chat Schemas"""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict


class SupportMessageResponse(BaseModel):
    """Support message response."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    sender_role: str  # "user" or "ai"
    content: str
    created_at: datetime


class SupportConversationResponse(BaseModel):
    """Support conversation summary."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    status: str  # "active", "resolved", "archived"
    message_count: int
    last_message_at: Optional[datetime] = None
    created_at: datetime
    resolved_at: Optional[datetime] = None
