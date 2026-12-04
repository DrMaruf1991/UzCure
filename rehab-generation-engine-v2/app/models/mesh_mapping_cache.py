"""
MeSH Mapping Cache -- v3.0 Layer 3g
Deterministic ICD-10 -> MeSH term mapping for precise PubMed queries.
Source: UMLS Metathesaurus 2025AA, NLM MeSH Browser, WHO ICD-10-CM 2025
Evidence: Lowe & Barnett (2004) PMID:15523479
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, Boolean, DateTime, Text, Index
from sqlalchemy.dialects.postgresql import UUID
from app.db.database import Base


class MeshMappingCache(Base):
    __tablename__ = "mesh_mapping_cache"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    icd10_code = Column(String(10), nullable=False, index=True)
    icd10_description = Column(String(255), nullable=False)
    mesh_descriptor_id = Column(String(20), nullable=False)
    mesh_term = Column(String(255), nullable=False)
    mesh_tree_numbers = Column(Text, nullable=True)
    mesh_scope_note = Column(Text, nullable=True)
    mapping_source = Column(String(30), nullable=False, default="umls")
    mapping_confidence = Column(String(10), nullable=False, default="HIGH")
    is_exact_match = Column(Boolean, default=True)
    umls_cui = Column(String(15), nullable=True)
    pubmed_query_term = Column(String(255), nullable=False)
    include_subheadings = Column(Text, nullable=True)
    exclude_subheadings = Column(Text, nullable=True)
    rehab_specialty = Column(String(50), nullable=True)
    is_rehab_relevant = Column(Boolean, default=True)
    is_active = Column(Boolean, default=True, nullable=False)
    version = Column(Integer, default=1)
    verified_by = Column(String(100), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_mesh_mapping_icd10_mesh", "icd10_code", "mesh_descriptor_id", unique=True),
        Index("ix_mesh_mapping_specialty", "rehab_specialty"),
    )

    def to_dict(self):
        return {
            "icd10_code": self.icd10_code,
            "icd10_description": self.icd10_description,
            "mesh_descriptor_id": self.mesh_descriptor_id,
            "mesh_term": self.mesh_term,
            "pubmed_query_term": self.pubmed_query_term,
            "mapping_confidence": self.mapping_confidence,
            "is_exact_match": self.is_exact_match,
            "rehab_specialty": self.rehab_specialty,
            "is_active": self.is_active,
        }
