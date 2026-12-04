"""
GuidelineVersion — DB-backed guideline version registry.
Replaces GUIDELINE_VERSION_REGISTRY hardcoded dict. Enables freshness scanning.
Fix 13 of 25.
"""

from sqlalchemy import Column, Integer, String, Boolean, DateTime, Date, func
from app.db.database import Base


class GuidelineVersion(Base):
    __tablename__ = "guideline_versions"

    id = Column(Integer, primary_key=True, index=True)
    guideline_id = Column(
        String(50),
        nullable=False,
        unique=True,
        index=True,
        comment="Short key e.g. AHA_HF_2022, KDIGO_CKD_2024",
    )
    society = Column(String(200), nullable=False)
    seed_version = Column(String(50), nullable=True)
    prompt_version = Column(String(50), nullable=True)
    full_citation = Column(String(1000), nullable=False)
    pmid = Column(String(20), nullable=True)
    doi = Column(String(100), nullable=True)
    last_verified = Column(Date, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
