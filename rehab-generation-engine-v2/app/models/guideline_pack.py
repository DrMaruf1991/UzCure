"""
Guideline Packs — v6.1 Table 10
Versioned clinical practice guideline bundles.
Citation: AAOS_KNEE_OA_2025_v1, page 14, chunk 14-03, offset 2847-3102.
Time-Machine: plan_id + frozen pack_ids + chunk_ids = exact evidence reconstruction.
"""

from sqlalchemy import Column, String, Date, Boolean, DateTime, ARRAY
from sqlalchemy.sql import func
from app.db.database import Base


class GuidelinePack(Base):
    __tablename__ = "guideline_packs"

    pack_id = Column(String(50), primary_key=True)
    source_org = Column(String(255), nullable=False)
    title = Column(String(500), nullable=False)
    version_date = Column(Date, nullable=False)
    doc_sha256 = Column(String(64), nullable=False)
    specialty = Column(String(50), nullable=True)
    conditions_covered = Column(ARRAY(String), nullable=True)
    evidence_grade = Column(String(20), nullable=True)
    language = Column(String(35), default="en")
    is_active = Column(Boolean, default=True)
    superseded_by = Column(String(50), nullable=True)
    expiry_notification_sent = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
