"""Persisted source record for a patient imported from an external referral.

The patient enrollment is the current clinical identity inside UzCure. This
record preserves how that enrollment arrived: who referred the patient, when,
why, and the medication/allergy context that accompanied the referral.

Referral narrative is PHI and is encrypted at rest. ``clinic_id`` is mandatory
so the row can be protected by the same database-level tenant isolation as the
patient enrollment it created.
"""

from sqlalchemy import CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, String
from sqlalchemy.sql import func

from app.core.encryption import EncryptedString, EncryptedText
from app.db.database import Base


class PatientReferral(Base):
    __tablename__ = "patient_referrals"
    __table_args__ = (
        CheckConstraint(
            "urgency IN ('routine', 'urgent', 'emergency')",
            name="ck_patient_referrals_urgency",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(
        Integer,
        ForeignKey("clinics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    patient_id = Column(
        Integer,
        ForeignKey("patients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    imported_by_doctor_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    referring_institution = Column(EncryptedString(1024), nullable=True)
    referring_doctor = Column(EncryptedString(512), nullable=True)
    referring_department = Column(String(100), nullable=True)
    referral_date = Column(Date, nullable=True)
    reason_for_referral = Column(EncryptedText, nullable=True)
    current_medications = Column(EncryptedText, nullable=True)
    allergies = Column(EncryptedText, nullable=True)
    urgency = Column(String(20), nullable=False, default="routine", index=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
