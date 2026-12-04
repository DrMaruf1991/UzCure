"""
ComorbidityPriority — Severity-based ordering for comorbidity conflict resolution.
Higher weight = stricter safety constraints take precedence.
Fix 18 of 25.
"""

from sqlalchemy import Column, Integer, String, Boolean, DateTime, func
from app.db.database import Base


class ComorbidityPriority(Base):
    __tablename__ = "comorbidity_priorities"

    id = Column(Integer, primary_key=True, index=True)
    condition_category = Column(String(50), nullable=False, unique=True, index=True)
    priority_weight = Column(
        Integer, nullable=False, default=5, comment="1-10, higher = stricter safety constraints"
    )
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
