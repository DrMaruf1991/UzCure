"""
Education Registry — v6.1 Table 17
Patient education blocks attached to plans. Trilingual, cognitive-level aware.
Categories: safety, condition, medication, lifestyle, pacing.
"""

from sqlalchemy import Column, Integer, String, Text, Boolean, ARRAY
from app.db.database import Base


class EducationEntry(Base):
    __tablename__ = "education_registry"

    id = Column(Integer, primary_key=True, index=True)
    education_id = Column(String(30), nullable=False, unique=True, index=True)
    title_en = Column(String(255), nullable=False)
    title_ru = Column(String(255), nullable=True)
    title_uz = Column(String(255), nullable=True)
    title_uz_cyrl = Column(String(255), nullable=True)
    content_en = Column(Text, nullable=False)
    content_ru = Column(Text, nullable=True)
    content_uz = Column(Text, nullable=True)
    content_uz_cyrl = Column(Text, nullable=True)
    category = Column(
        String(30), nullable=False
    )  # safety, condition, medication, lifestyle, pacing
    conditions_icd10 = Column(ARRAY(String), nullable=True)
    phases = Column(ARRAY(String), nullable=True)
    is_mandatory = Column(Boolean, default=False)
    cognitive_level = Column(String(10), default="STANDARD")  # SIMPLE, STANDARD, COMPLEX
    evidence_source = Column(String(255), nullable=True)
    evidence_tier = Column(Integer, default=2)
    version = Column(Integer, default=1)
    is_active = Column(Boolean, default=True)
