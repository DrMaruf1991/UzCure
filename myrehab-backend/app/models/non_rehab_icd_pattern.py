"""
NonRehabIcdPattern — ICD-10 patterns that bypass rehabilitation entirely.
Router queries this table BEFORE keyword-based checks.
Fix 1a of 25.
"""

from sqlalchemy import Column, Integer, String, JSON, Boolean, DateTime, func
from app.db.database import Base


class NonRehabIcdPattern(Base):
    __tablename__ = "non_rehab_icd_patterns"

    id = Column(Integer, primary_key=True, index=True)
    icd_prefix = Column(
        String(10),
        nullable=False,
        unique=True,
        index=True,
        comment="ICD-10 prefix to match, e.g. C*, F20, K72, N18.5",
    )
    exclusion_keywords = Column(
        JSON,
        nullable=True,
        default=list,
        comment="Keywords that EXCLUDE this pattern (e.g. survivor, post-chemo)",
    )
    reason_en = Column(String(500), nullable=False)
    reason_ru = Column(String(500), nullable=False)
    reason_uz = Column(String(500), nullable=False)
    guidance_en = Column(String(500), nullable=False)
    guidance_ru = Column(String(500), nullable=False)
    guidance_uz = Column(String(500), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
