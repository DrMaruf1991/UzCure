"""Verified primary-source authority records for specialty personalization."""

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.db.database import Base


class SpecialtyEvidenceSource(Base):
    __tablename__ = "specialty_evidence_sources"
    __table_args__ = (
        UniqueConstraint(
            "specialty", "source_url", "version", name="uq_specialty_evidence_source_version"
        ),
    )

    id = Column(Integer, primary_key=True)
    specialty = Column(String(100), nullable=False, index=True)
    subspecialty = Column(String(100), nullable=True, index=True)
    organization = Column(String(240), nullable=False)
    title = Column(Text, nullable=False)
    source_type = Column(String(40), nullable=False)
    publication_date = Column(Date, nullable=True)
    updated_date = Column(Date, nullable=True)
    jurisdiction_scope = Column(String(240), nullable=False)
    version = Column(String(80), nullable=False)
    source_url = Column(Text, nullable=False)
    source_identifier = Column(String(240), nullable=True)
    applicability = Column(Text, nullable=False)
    original_language = Column(String(16), nullable=False, default="en")
    available_locales = Column(JSON, nullable=False, default=list)
    superseded = Column(Boolean, nullable=False, default=False, index=True)
    superseded_by_id = Column(Integer, ForeignKey("specialty_evidence_sources.id"), nullable=True)
    verification_status = Column(String(24), nullable=False, default="pending", index=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    verified_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ContentEvidenceLink(Base):
    __tablename__ = "content_evidence_links"
    __table_args__ = (
        UniqueConstraint(
            "content_type", "content_id", "source_id", name="uq_content_evidence_link"
        ),
    )

    id = Column(Integer, primary_key=True)
    content_type = Column(String(40), nullable=False, index=True)
    content_id = Column(Integer, nullable=False, index=True)
    source_id = Column(
        Integer,
        ForeignKey("specialty_evidence_sources.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    evidence_context = Column(Text, nullable=False)
    agreement_status = Column(String(24), nullable=False, default="single_source")
    comparison_note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
