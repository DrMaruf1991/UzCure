"""Nurse Visit Model"""

from sqlalchemy import Column, Integer, String, DateTime, Date, Text, ForeignKey
from sqlalchemy.sql import func
from app.core.encryption import (
    EncryptedFloat,
    EncryptedJSON,
    EncryptedString,
    EncryptedText,
)
from app.db.database import Base


class NurseVisit(Base):
    __tablename__ = "nurse_visits"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    # PHI: direct identifier. Plaintext until 2026-07-28.
    patient_name = Column(EncryptedString(512), nullable=False)
    # PHI: a patient's home address.
    patient_address = Column(EncryptedText(), nullable=False)
    # PHI: home coordinates. Never compared numerically anywhere —
    # verified before encrypting, since ciphertext kills range scans.
    latitude = Column(EncryptedFloat(), nullable=True)
    longitude = Column(EncryptedFloat(), nullable=True)
    visit_type = Column(String(50), nullable=False)  # micro_visit, patronage, home_rehab
    scheduled_date = Column(Date, nullable=False)
    scheduled_time = Column(String(10), nullable=False)
    status = Column(String(50), default="scheduled")  # scheduled, in_progress, completed, cancelled
    priority = Column(String(20), default="medium")  # high, medium, low
    # PHI: free-text clinical notes.
    notes = Column(EncryptedText(), nullable=True)
    assigned_nurse = Column(String(255), nullable=False)
    # D-04: reliable FK link to the nurse user (preferred over the name string above,
    # which is kept for back-compat). Nullable so legacy/unmatched rows still load.
    assigned_nurse_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    outcome = Column(Text, nullable=True)
    # PHI: recorded clinical measurements.
    vitals = Column(EncryptedJSON, nullable=True)
    nurse_latitude = Column(EncryptedFloat(), nullable=True)
    nurse_longitude = Column(EncryptedFloat(), nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
