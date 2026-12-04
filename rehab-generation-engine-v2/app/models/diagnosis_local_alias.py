"""
Diagnosis Local Aliases — v6.1 Table 29
Maps Russian/Uzbek diagnosis terms to ICD-10 codes.
Example: 'гонартроз' -> M17.0
"""

from sqlalchemy import Column, Integer, String, Boolean
from app.db.database import Base


class DiagnosisLocalAlias(Base):
    __tablename__ = "diagnosis_local_aliases"

    id = Column(Integer, primary_key=True, index=True)
    local_term = Column(String(255), nullable=False)
    local_term_normalized = Column(String(255), nullable=True, index=True)
    icd10_code = Column(String(10), nullable=False, index=True)
    icd10_name_en = Column(String(255), nullable=True)
    language = Column(String(35), default="ru")  # ru, uz
    is_verified = Column(Boolean, default=False)
    version = Column(Integer, default=1)
