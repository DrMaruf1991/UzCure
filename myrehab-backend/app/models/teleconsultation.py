"""
Teleconsultation Model
======================
Video consultations between doctors and patients.
Created: v0.5.3
"""

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean, Text
from sqlalchemy.sql import func
from app.db.database import Base
import secrets


class TeleconsultSession(Base):
    """Video consultation sessions."""

    __tablename__ = "teleconsult_sessions"

    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # Session details
    session_code = Column(String(20), unique=True, nullable=False)  # For joining
    title = Column(String(200), nullable=True)

    # Scheduling
    scheduled_at = Column(DateTime(timezone=True), nullable=False)
    duration_minutes = Column(Integer, default=30)
    timezone = Column(String(50), default="UTC")

    # Status
    status = Column(
        String(20), default="scheduled"
    )  # scheduled, in_progress, completed, cancelled, no_show

    # Actual times
    started_at = Column(DateTime(timezone=True), nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    actual_duration_minutes = Column(Integer, nullable=True)

    # Video platform (provider-agnostic: zoom, teams, custom, etc.)
    platform = Column(String(50), nullable=True)
    room_url = Column(String(500), nullable=True)

    # Recording
    is_recorded = Column(Boolean, default=False)
    recording_url = Column(String(500), nullable=True)
    recording_consent = Column(Boolean, default=False)

    # Notes
    doctor_notes = Column(Text, nullable=True)
    patient_feedback = Column(Text, nullable=True)
    patient_rating = Column(Integer, nullable=True)  # 1-5

    # Plan updates made during session
    plan_modified = Column(Boolean, default=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    @classmethod
    def generate_session_code(cls):
        return secrets.token_hex(4).upper()  # e.g., "A1B2C3D4"


class TeleconsultReminder(Base):
    """Reminders for upcoming sessions."""

    __tablename__ = "teleconsult_reminders"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("teleconsult_sessions.id"), nullable=False, index=True)
    recipient_type = Column(String(20), nullable=False)  # doctor, patient
    recipient_id = Column(Integer, nullable=False)

    # Reminder timing
    remind_before_minutes = Column(Integer, default=30)  # 30 min before
    scheduled_for = Column(DateTime(timezone=True), nullable=False)

    # Delivery
    sent = Column(Boolean, default=False)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    sent_via = Column(String(20), nullable=True)  # sms, push, telegram

    created_at = Column(DateTime(timezone=True), server_default=func.now())


class TeleconsultAvailability(Base):
    """Doctor availability slots for teleconsultation."""

    __tablename__ = "teleconsult_availability"

    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    # Day and time
    day_of_week = Column(Integer, nullable=False)  # 0=Monday, 6=Sunday
    start_time = Column(String(5), nullable=False)  # "09:00"
    end_time = Column(String(5), nullable=False)  # "17:00"

    # Slot duration
    slot_duration_minutes = Column(Integer, default=30)

    is_active = Column(Boolean, default=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
