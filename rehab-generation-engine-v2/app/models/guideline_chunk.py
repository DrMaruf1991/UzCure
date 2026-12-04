"""
Guideline Chunks - v3.0 Table 11
v3.0 UPGRADE: Added decay_status for Evidence Decay Monitor (L3h).
"""

from sqlalchemy import Column, Integer, String, Text, DateTime, ARRAY, Float, ForeignKey
from sqlalchemy.sql import func
from app.db.database import Base


class GuidelineChunk(Base):
    __tablename__ = "guideline_chunks"

    chunk_id = Column(String(50), primary_key=True)
    pack_id = Column(String(50), ForeignKey("guideline_packs.pack_id"), nullable=False, index=True)
    page_number = Column(Integer, nullable=True)
    chunk_index = Column(Integer, nullable=True)
    offset_start = Column(Integer, nullable=True)
    offset_end = Column(Integer, nullable=True)
    content_text = Column(Text, nullable=False)
    content_hash = Column(String(64), nullable=True)
    embedding_vector = Column(ARRAY(Float), nullable=True)
    embedding_model = Column(String(50), nullable=True)
    evidence_tier = Column(Integer, default=1)
    topics = Column(ARRAY(String), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # v3.0: Evidence Decay Monitor (L3h)
    decay_status = Column(String(15), nullable=True, default="current")
    source_pub_year = Column(Integer, nullable=True)
