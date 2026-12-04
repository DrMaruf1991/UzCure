"""
Patient Allergies — v6.1 Table 24
Tracks allergies for equipment_materials matching (e.g., latex allergy -> no latex bands).
"""

from sqlalchemy import Column, Integer, String, DateTime
from sqlalchemy.sql import func
from app.core.encryption import EncryptedString
from app.db.database import Base


class PatientAllergy(Base):
    __tablename__ = "patient_allergies"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, nullable=False, index=True)
    allergy_type = Column(String(20), nullable=False)  # DRUG, MATERIAL, FOOD, ENVIRONMENTAL
    allergen = Column(EncryptedString(512), nullable=False)
    severity = Column(String(20), default="MODERATE")  # MILD, MODERATE, SEVERE
    reported_at = Column(DateTime(timezone=True), server_default=func.now())
    reported_by = Column(String(100), nullable=True)
