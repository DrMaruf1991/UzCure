"""
GenerationConfig — Per-specialty LLM generation parameters.
Lower temperature for high-risk specialties (cardiac, oncology).
Fix 16 of 25.
"""

from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, func
from app.db.database import Base


class GenerationConfig(Base):
    __tablename__ = "generation_configs"

    id = Column(Integer, primary_key=True, index=True)
    specialty = Column(String(50), nullable=False, unique=True, index=True)
    temperature = Column(Float, nullable=False, default=0.4)
    max_tokens = Column(Integer, nullable=False, default=8192)
    require_evidence = Column(Boolean, nullable=False, default=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
