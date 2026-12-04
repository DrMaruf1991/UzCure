"""Message Model - In-app messaging between doctors and patients."""

from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Enum as SQLEnum, Boolean
from sqlalchemy.orm import relationship
import enum
from app.db.database import Base


class MessageType(str, enum.Enum):
    TEXT = "text"
    ANNOUNCEMENT = "announcement"
    SYSTEM = "system"
    ALERT = "alert"
    PLAN_UPDATE = "plan_update"
    IMAGE = "image"
    FILE = "file"
    VIDEO = "video"


class Message(Base):
    __tablename__ = "messages"
    id = Column(Integer, primary_key=True, index=True)
    doctor_patient_id = Column(Integer, ForeignKey("doctor_patient.id"), nullable=False, index=True)
    sender_role = Column(String(20), nullable=False)
    sender_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    message_type = Column(SQLEnum(MessageType, native_enum=False, length=20), default=MessageType.TEXT)
    content = Column(Text, nullable=False)
    is_deleted = Column(Boolean, nullable=False, default=False, server_default="false")
    edited_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    read_at = Column(DateTime, nullable=True)
    trigger_type = Column(String(50), nullable=True)
    trigger_id = Column(Integer, nullable=True)
    # Server-generated file name inside upload_dir("chat", doctor_patient_id);
    # never the client's. attachment_name is the original, for display only.
    attachment_path = Column(String(255), nullable=True)
    attachment_name = Column(String(255), nullable=True)
    attachment_size = Column(Integer, nullable=True)
    attachment_mime = Column(String(100), nullable=True)
    doctor_patient = relationship("DoctorPatient", back_populates="messages")
    sender = relationship("User", foreign_keys=[sender_id])

    @property
    def is_read(self):
        return self.read_at is not None

    def mark_read(self):
        if not self.read_at:
            self.read_at = datetime.now(timezone.utc)


class MessageTemplate(Base):
    __tablename__ = "message_templates"
    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    name = Column(String(100), nullable=False)
    category = Column(String(50), nullable=False)
    content_en = Column(Text, nullable=False)
    content_ru = Column(Text, nullable=True)
    content_uz = Column(Text, nullable=True)
    use_count = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    doctor = relationship("User", foreign_keys=[doctor_id])

    def get_content(self, language="en"):
        if language == "ru" and self.content_ru:
            return self.content_ru
        elif language == "uz" and self.content_uz:
            return self.content_uz
        return self.content_en
