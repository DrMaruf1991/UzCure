"""
Feature Flag Model — DB-backed feature toggles for canary rollout.
"""

from sqlalchemy import Column, Integer, String, Boolean, Float, DateTime, Text
from sqlalchemy.sql import func
from app.db.database import Base


class FeatureFlag(Base):
    __tablename__ = "feature_flags"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(
        String(100), unique=True, nullable=False, index=True
    )  # e.g., "multi_llm_failover"
    description = Column(Text, nullable=True)
    enabled = Column(Boolean, default=False, nullable=False)
    rollout_percentage = Column(Float, default=0.0)  # 0-100, for canary rollout
    allowed_clinics = Column(Text, nullable=True)  # JSON array of clinic_ids, null = all
    allowed_users = Column(Text, nullable=True)  # JSON array of user_ids, null = all
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<FeatureFlag({self.name}, enabled={self.enabled}, rollout={self.rollout_percentage}%)>"
