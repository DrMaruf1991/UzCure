"""
Condition-Society Map — Links medical conditions to relevant societies.
Replaces hardcoded society references in prompts.
"""

from sqlalchemy import Column, Integer, String, DateTime, Boolean
from sqlalchemy.sql import func
from app.db.database import Base


class ConditionSocietyMap(Base):
    __tablename__ = "condition_society_map"

    id = Column(Integer, primary_key=True, index=True)
    condition_code = Column(String(100), nullable=False, index=True)
    society_code = Column(String(50), nullable=False, index=True)
    is_primary = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
