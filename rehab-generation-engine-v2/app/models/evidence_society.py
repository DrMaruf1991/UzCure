"""
Evidence Societies — Whitelisted medical societies for citation validation.
"""

from sqlalchemy import Column, Integer, String, DateTime, JSON, Boolean
from sqlalchemy.sql import func
from app.db.database import Base


class EvidenceSociety(Base):
    __tablename__ = "evidence_societies"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(50), unique=True, nullable=False, index=True)  # AHA, WHO, ACSM
    full_name = Column(String(300), nullable=False)
    category = Column(String(100), nullable=True)  # global, neurological, cardiac, etc.
    website_url = Column(String(500), nullable=True)
    applicable_specialties = Column(JSON, nullable=True)  # ["neuro", "cardiac"]
    is_whitelisted = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
