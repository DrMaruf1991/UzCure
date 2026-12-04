"""
System Health Log — v6.1 Table 32
Monitors API availability, cache status, degradation events.
"""

from sqlalchemy import Column, Integer, String, DateTime, JSON
from sqlalchemy.sql import func
from app.db.database import Base


class SystemHealthLog(Base):
    __tablename__ = "system_health_log"

    id = Column(Integer, primary_key=True, index=True)
    event_type = Column(String(30), nullable=False, index=True)
    service = Column(String(50), nullable=False)
    severity = Column(String(10), nullable=False)
    details = Column(JSON, nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
