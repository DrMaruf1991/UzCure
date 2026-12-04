"""
Evidence Retraction Log (Table 38) — Layer 3b: Retraction Watchdog

Tracks retracted research studies (PMIDs) and their impact on
exercises, drug interactions, and guideline chunks in the system.

When a PMID is found retracted via PubMed, affected items are
auto-suspended until a human clinical reviewer confirms safety.
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, DateTime, Text, ARRAY
from sqlalchemy.dialects.postgresql import UUID
from app.db.database import Base


class EvidenceRetractionLog(Base):
    __tablename__ = "evidence_retraction_log"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # --- Retracted Study ---
    pmid = Column(String(20), nullable=False, unique=True, index=True)
    doi = Column(String(100), nullable=True)
    title = Column(Text, nullable=True)
    authors = Column(Text, nullable=True)
    journal = Column(String(255), nullable=True)
    original_pub_date = Column(DateTime(timezone=True), nullable=True)

    # --- Retraction Details ---
    retraction_date = Column(DateTime(timezone=True), nullable=False)
    retraction_reason = Column(Text, nullable=True)  # fraud, error, plagiarism, etc.
    retraction_source = Column(String(50), nullable=False)  # "pubmed", "retraction_watch", "manual"
    retraction_pmid = Column(String(20), nullable=True)  # PMID of retraction notice

    # --- Impact Assessment ---
    impacted_exercise_ids = Column(ARRAY(String), nullable=True)
    impacted_drug_interaction_ids = Column(ARRAY(String), nullable=True)
    impacted_guideline_chunk_ids = Column(ARRAY(String), nullable=True)
    impacted_safety_modifier_codes = Column(ARRAY(String), nullable=True)
    total_impacted_items = Column(Integer, default=0)

    # --- Status ---
    status = Column(
        String(20), default="SUSPENDED"
    )  # SUSPENDED, REVIEWED_SAFE, REVIEWED_REPLACED, DISMISSED
    auto_suspended_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    reviewed_by = Column(String(100), nullable=True)  # Doctor/admin who reviewed
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    review_notes = Column(Text, nullable=True)
    replacement_evidence = Column(
        Text, nullable=True
    )  # New PMID or guideline replacing retracted one

    # --- Metadata ---
    scan_batch_id = Column(String(50), nullable=True)  # Which watchdog run found this
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def to_dict(self):
        return {
            "id": str(self.id),
            "pmid": self.pmid,
            "title": self.title,
            "retraction_date": self.retraction_date.isoformat() if self.retraction_date else None,
            "retraction_reason": self.retraction_reason,
            "retraction_source": self.retraction_source,
            "impacted_exercise_ids": self.impacted_exercise_ids or [],
            "impacted_drug_interaction_ids": self.impacted_drug_interaction_ids or [],
            "impacted_guideline_chunk_ids": self.impacted_guideline_chunk_ids or [],
            "impacted_safety_modifier_codes": self.impacted_safety_modifier_codes or [],
            "total_impacted_items": self.total_impacted_items,
            "status": self.status,
            "reviewed_by": self.reviewed_by,
            "reviewed_at": self.reviewed_at.isoformat() if self.reviewed_at else None,
            "review_notes": self.review_notes,
            "replacement_evidence": self.replacement_evidence,
        }
