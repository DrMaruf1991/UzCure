"""
ICD-10 Keyword Map — Maps diagnosis keywords to ICD-10 codes.
DB-first layer on top of hardcoded ICD10_MAP in icd10_coder.py.
Admin can add CIS-market condition names without code deploys.
"""

from sqlalchemy import Column, Integer, String, Boolean
from sqlalchemy.sql import func
from sqlalchemy import DateTime
from app.db.database import Base


class ICD10KeywordMap(Base):
    __tablename__ = "icd10_keyword_map"

    id = Column(Integer, primary_key=True, index=True)
    keyword = Column(String(255), nullable=False, index=True, unique=True)
    icd10_code = Column(String(10), nullable=False, index=True)
    display_en = Column(String(255), nullable=True)
    display_ru = Column(String(255), nullable=True)
    display_uz = Column(String(255), nullable=True)
    language = Column(String(35), default="en")
    is_active = Column(Boolean, default=True)
    source = Column(String(50), default="seed")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
