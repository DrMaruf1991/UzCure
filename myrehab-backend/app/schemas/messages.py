"""Messaging Schemas"""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict


class MessageResponse(BaseModel):
    id: int
    sender_role: str
    sender_name: str
    content: str
    message_type: str
    created_at: datetime
    read_at: Optional[datetime]
    is_mine: bool
    is_deleted: bool = False
    edited_at: Optional[datetime] = None
    attachment_url: Optional[str] = None
    attachment_name: Optional[str] = None
    attachment_size: Optional[int] = None
    attachment_mime: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


class ConversationSummary(BaseModel):
    patient_id: int
    patient_name: str
    last_message: Optional[str]
    last_message_at: Optional[datetime]
    unread_count: int
    # Patient's real last-active time (latest session), distinct from
    # last_message_at — drives the "last seen" presence label.
    patient_last_seen_at: Optional[datetime] = None
