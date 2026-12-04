"""
RoutingTriggerRule — DB-backed rules for MONITORING_ONLY, SPECIALIST_REQUIRED, REHAB_DEFERRED.
Fix 1b of 25.
"""

from sqlalchemy import Column, Integer, String, JSON, Boolean, DateTime, func
from app.db.database import Base


class RoutingTriggerRule(Base):
    __tablename__ = "routing_trigger_rules"

    id = Column(Integer, primary_key=True, index=True)
    verdict = Column(
        String(30),
        nullable=False,
        index=True,
        comment="monitoring_only | specialist_required | rehab_deferred",
    )
    keyword_patterns = Column(
        JSON,
        nullable=False,
        default=list,
        comment="List of keyword/regex patterns to match in case text",
    )
    required_documentation = Column(
        JSON,
        nullable=True,
        default=list,
        comment="Documentation that must be absent to trigger this rule",
    )
    reason_en = Column(String(500), nullable=False)
    reason_ru = Column(String(500), nullable=False)
    reason_uz = Column(String(500), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
