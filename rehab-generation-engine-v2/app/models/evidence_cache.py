"""
Evidence Cache - Pre-ingested PubMed results for offline-first retrieval. v3.0: +population_filter, +decay_flags.
v3.0 UPGRADE: Added 6 audit columns.
"""

from sqlalchemy import Column, Integer, String, Text, DateTime, Boolean, JSON, Index
from sqlalchemy.sql import func
from app.db.database import Base


class EvidenceCache(Base):
    __tablename__ = "evidence_cache"

    id = Column(Integer, primary_key=True, index=True)
    condition = Column(String(255), nullable=False, index=True)
    intervention = Column(String(255), nullable=False, index=True)
    lookup_key = Column(String(64), unique=True, nullable=False, index=True)
    results_json = Column(JSON, nullable=False, default=[])
    result_count = Column(Integer, default=0)
    evidence_level = Column(String(1), default="C")
    evidence_confidence = Column(String(20), default="Limited")
    sr_count = Column(Integer, default=0)
    rct_count = Column(Integer, default=0)
    prompt_text = Column(Text, nullable=True)
    source = Column(String(20), default="pubmed")
    refreshed_at = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    is_active = Column(Boolean, default=True)

    # v3.0 Audit Columns
    query_string = Column(Text, nullable=True)
    filters_applied = Column(JSON, nullable=True)
    service_version = Column(String(10), nullable=True)
    grading_method = Column(String(30), nullable=True, default="pubtype_metadata")
    population_filter = Column(JSON, nullable=True)
    decay_flags = Column(JSON, nullable=True)

    __table_args__ = (
        Index("ix_evidence_cache_condition_intervention", "condition", "intervention"),
    )
