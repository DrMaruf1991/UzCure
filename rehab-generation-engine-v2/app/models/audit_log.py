"""MED-11: Audit Log DB Model"""

from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, DateTime, Text, Index
from app.db.database import Base


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)
    event_type = Column(String(100), nullable=False, index=True)
    actor_id = Column(Integer, nullable=True, index=True)
    actor_role = Column(String(50), nullable=True)
    resource_type = Column(String(100), nullable=True)
    resource_id = Column(String(100), nullable=True)
    action = Column(String(50), nullable=False)
    detail = Column(Text, nullable=True)
    ip_address = Column(String(45), nullable=True)
    success = Column(String(10), default="true")
    # Tamper-evident hash chain (see app/services/audit_chain.py). NULL means
    # "not yet chained" (pre-chain era or awaiting the single-writer worker).
    record_hash = Column(String(64), nullable=True)
    prev_hash = Column(String(64), unique=True, nullable=True, index=True)
    __table_args__ = (
        Index("idx_audit_actor_time", "actor_id", "timestamp"),
        Index("idx_audit_resource", "resource_type", "resource_id"),
    )
