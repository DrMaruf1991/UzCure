"""
Patient Consent — v6.1 Table 28
Patient consent records by consent_type, with revocation support:
the v6.1 evidence-chain consent with revocation_effect.
"""

from sqlalchemy import Column, Integer, String, Text, Boolean, DateTime
from app.core.encryption import EncryptedText
from app.db.database import Base


class PatientConsentRecord(Base):
    __tablename__ = "patient_consent_records"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, nullable=False, index=True)
    consent_type = Column(
        String(30), nullable=False
    )  # AI_PLAN_GENERATION, DATA_PROCESSING, RESEARCH
    consent_given = Column(Boolean, nullable=False)
    consent_text_shown = Column(EncryptedText, nullable=False)
    given_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revocation_effect = Column(Text, nullable=True)  # What happens when revoked
