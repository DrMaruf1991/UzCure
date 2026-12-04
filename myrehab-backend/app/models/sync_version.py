"""
Sync Version — Track data versions for offline-first sync.
Each record change increments a global version counter.
Clients track their last_synced_version and pull deltas.
"""

from sqlalchemy import Column, Integer, String, DateTime
from sqlalchemy.sql import func
from app.db.database import Base


class SyncVersion(Base):
    __tablename__ = "sync_versions"

    id = Column(Integer, primary_key=True, index=True)
    table_name = Column(String(100), nullable=False, index=True)  # "rehab_plans", "daily_tasks"
    record_id = Column(Integer, nullable=False)
    operation = Column(String(10), nullable=False)  # INSERT, UPDATE, DELETE
    version = Column(Integer, nullable=False, index=True)  # Global monotonic counter
    data_hash = Column(String(64), nullable=True)  # SHA-256 for conflict detection
    user_id = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
