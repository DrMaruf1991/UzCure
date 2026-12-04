# STATUS: ACTIVE — mdt_* tables used by MDT collaboration API (REST + WebSocket endpoints).
# See app/api/endpoints/mdt.py for consumers.
"""
MDT Collaboration Model
=======================
Multidisciplinary Team collaboration for patient care.
Created: v0.8.0
"""

from app.db.database import Base
from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    ForeignKey,
    Boolean,
    Text,
    JSON,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.encryption import EncryptedString, EncryptedText


class MdtTeam(Base):
    """MDT Team definition for a patient. Tenancy = clinic_id (lead doctor's clinic)."""

    __tablename__ = "mdt_teams"

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=False, index=True
    )

    team_name = Column(String(200), nullable=True)
    lead_doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    patient = relationship("Patient", backref="mdt_team")
    lead_doctor = relationship("User", foreign_keys=[lead_doctor_id])
    members = relationship("MdtMember", back_populates="team", cascade="all, delete-orphan")
    meetings = relationship("MdtMeeting", back_populates="team", cascade="all, delete-orphan")
    chat_messages = relationship(
        "MdtChatMessage", back_populates="team", cascade="all, delete-orphan"
    )


class MdtMember(Base):
    """MDT Team member."""

    __tablename__ = "mdt_members"

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(
        Integer, ForeignKey("mdt_teams.id", ondelete="SET NULL"), nullable=False, index=True
    )
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # Null if external

    # Member details
    name = Column(String(200), nullable=False)
    role = Column(
        String(100), nullable=False
    )  # physician, pt, ot, slp, nurse, social_worker, dietitian, psychologist
    specialty = Column(String(100), nullable=True)
    email = Column(String(255), nullable=True)
    phone = Column(EncryptedString(512), nullable=True)

    # External member (not in system)
    is_external = Column(Boolean, default=False)
    external_organization = Column(String(200), nullable=True)

    is_active = Column(Boolean, default=True)
    joined_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    team = relationship("MdtTeam", back_populates="members")
    user = relationship("User", foreign_keys=[user_id])


class MdtMeeting(Base):
    """MDT Meeting/Conference."""

    __tablename__ = "mdt_meetings"

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(
        Integer, ForeignKey("mdt_teams.id", ondelete="SET NULL"), nullable=False, index=True
    )

    # Meeting details
    meeting_date = Column(DateTime(timezone=True), nullable=False)
    meeting_type = Column(
        String(50), default="regular"
    )  # regular, urgent, discharge_planning, case_review
    status = Column(String(30), default="scheduled")  # scheduled, in_progress, completed, cancelled

    # Agenda and notes
    agenda = Column(Text, nullable=True)
    discussion_notes = Column(EncryptedText, nullable=True)  # PHI: encrypted at rest
    decisions = Column(JSON, nullable=True)  # List of decisions made
    action_items = Column(JSON, nullable=True)  # List of action items with assignees

    # Duration + precise status timestamps. ``duration_minutes`` is the planned
    # length; ``started_at`` / ``ended_at`` are stamped when the meeting moves
    # to in_progress / completed so the UI can show "in progress for 12m".
    duration_minutes = Column(Integer, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)

    # Attendees
    attendees = Column(JSON, nullable=True)  # List of member IDs who attended

    # Invited user ids (subset of team members + the patient) — the inviter
    # lists them at create time and every row gets a Notification.
    invited_user_ids = Column(JSON, nullable=True)

    # Recording
    is_recorded = Column(Boolean, default=False)
    recording_url = Column(String(500), nullable=True)

    # Follow-up
    follow_up_date = Column(DateTime(timezone=True), nullable=True)
    follow_up_notes = Column(EncryptedText, nullable=True)  # PHI: encrypted at rest

    created_by = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    team = relationship("MdtTeam", back_populates="meetings")
    creator = relationship("User", foreign_keys=[created_by])


class MdtNote(Base):
    """MDT collaborative notes."""

    __tablename__ = "mdt_notes"

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(
        Integer, ForeignKey("mdt_teams.id", ondelete="SET NULL"), nullable=False, index=True
    )
    meeting_id = Column(
        Integer, ForeignKey("mdt_meetings.id", ondelete="SET NULL"), nullable=True, index=True
    )

    author_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    author_role = Column(String(100), nullable=True)  # e.g., "Physical Therapist"

    note_type = Column(String(50), default="general")  # general, progress, concern, recommendation
    content = Column(Text, nullable=False)

    # Visibility
    is_urgent = Column(Boolean, default=False)
    requires_response = Column(Boolean, default=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    author = relationship("User", foreign_keys=[author_id])


class MdtChatMessage(Base):
    """MDT team group chat message."""

    __tablename__ = "mdt_chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(
        Integer, ForeignKey("mdt_teams.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sender_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    message_type = Column(String(30), default="text", nullable=False)
    content = Column(Text, nullable=False)
    reply_to_message_id = Column(
        Integer, ForeignKey("mdt_chat_messages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_deleted = Column(Boolean, default=False, nullable=False)
    edited_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    team = relationship("MdtTeam", back_populates="chat_messages")
    sender = relationship("User", foreign_keys=[sender_id])
    reply_to = relationship("MdtChatMessage", remote_side=[id], foreign_keys=[reply_to_message_id])
    read_receipts = relationship(
        "MdtChatMessageRead", back_populates="message", cascade="all, delete-orphan"
    )


class MdtChatMessageRead(Base):
    """Per-user read receipt for MDT chat messages."""

    __tablename__ = "mdt_chat_message_reads"
    __table_args__ = (UniqueConstraint("message_id", "user_id", name="uq_mdt_chat_message_read"),)

    id = Column(Integer, primary_key=True, index=True)
    message_id = Column(
        Integer, ForeignKey("mdt_chat_messages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    read_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    message = relationship("MdtChatMessage", back_populates="read_receipts")
    user = relationship("User", foreign_keys=[user_id])


# Role definitions for MDT
MDT_ROLES = [
    {"code": "physician", "name": "Physician", "icon": "medical_services"},
    {"code": "pt", "name": "Physical Therapist", "icon": "accessibility_new"},
    {"code": "ot", "name": "Occupational Therapist", "icon": "pan_tool"},
    {"code": "slp", "name": "Speech-Language Pathologist", "icon": "record_voice_over"},
    {"code": "nurse", "name": "Nurse", "icon": "local_hospital"},
    {"code": "social_worker", "name": "Social Worker", "icon": "people"},
    {"code": "dietitian", "name": "Dietitian", "icon": "restaurant"},
    {"code": "psychologist", "name": "Psychologist", "icon": "psychology"},
    {"code": "case_manager", "name": "Case Manager", "icon": "assignment_ind"},
    {"code": "pharmacist", "name": "Pharmacist", "icon": "medication"},
    {"code": "other", "name": "Other Specialist", "icon": "person"},
]
