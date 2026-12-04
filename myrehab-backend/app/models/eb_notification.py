"""
Evidence-Based Notification Models v1.0
=======================================
DB-backed content for education, fear reassurance, nutrition tips,
and the doctor EB evidence feed.

Architecture principle: repo = stable logic, DB = changing evidence content.
These tables replace hardcoded dicts in notification_jobs.py.

Created: 2026-03-22
"""

from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    DateTime,
    Date,
    ForeignKey,
    Index,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.sql import func
from app.db.database import Base


class EBContent(Base):
    """
    DB-backed education, fear reassurance, nutrition, and contextual content.
    Replaces hardcoded EDUCATION_FACTS and FEAR_REASSURANCE_MESSAGES.
    Trilingual (en/ru/uz). Versioned. Admin-updatable.
    """

    __tablename__ = "eb_content"

    id = Column(Integer, primary_key=True, autoincrement=True)
    content_type = Column(String(50), nullable=False, index=True)
    # content_type values: education_micro, fear_reassurance, nutrition_tip, contextual_tip
    condition_category = Column(String(100), nullable=False, index=True)
    # condition_category values: disc_herniation, stroke, knee_oa, cardiac, chronic_pain, default, all
    title_en = Column(Text, nullable=False)
    title_ru = Column(Text, nullable=True)
    title_uz = Column(Text, nullable=True)
    body_en = Column(Text, nullable=False)
    body_ru = Column(Text, nullable=True)
    body_uz = Column(Text, nullable=True)
    evidence_source = Column(String(500), nullable=True)
    evidence_level = Column(String(10), nullable=True)
    pmid = Column(String(20), nullable=True)
    sort_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True, index=True)
    version = Column(Integer, default=1)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (Index("ix_eb_content_type_category", "content_type", "condition_category"),)

    def get_title(self, language: str = "en") -> str:
        if language == "ru" and self.title_ru:
            return self.title_ru
        if language == "uz" and self.title_uz:
            return self.title_uz
        return self.title_en

    def get_body(self, language: str = "en") -> str:
        if language == "ru" and self.body_ru:
            return self.body_ru
        if language == "uz" and self.body_uz:
            return self.body_uz
        return self.body_en


class EBEvidenceStore(Base):
    """
    Ingested PubMed/guideline evidence for doctor EB feed.
    Populated by eb_ingestion_service.py via PubMed API.
    Never hardcoded — always from external retrieval.
    """

    __tablename__ = "eb_evidence_store"

    id = Column(Integer, primary_key=True, autoincrement=True)
    pmid = Column(String(20), nullable=True, unique=True, index=True)
    doi = Column(String(100), nullable=True)
    title = Column(Text, nullable=False)
    abstract_text = Column(Text, nullable=True)
    study_type = Column(String(50), nullable=True)
    # rct, meta_analysis, systematic_review, guideline, practice_changing
    evidence_level = Column(String(10), nullable=True)
    sample_size = Column(Integer, nullable=True)
    specialty_tags = Column(ARRAY(String(100)), nullable=True)
    condition_tags = Column(ARRAY(String(100)), nullable=True)
    source_society = Column(String(200), nullable=True)
    published_date = Column(Date, nullable=True)
    ingested_at = Column(DateTime(timezone=True), server_default=func.now())
    # Claude-generated micro-format summaries
    summary_en = Column(Text, nullable=True)
    summary_ru = Column(Text, nullable=True)
    summary_uz = Column(Text, nullable=True)
    what_changed = Column(Text, nullable=True)
    why_it_matters = Column(Text, nullable=True)
    action_for_doctor = Column(Text, nullable=True)
    is_urgent = Column(Boolean, default=False)
    is_retracted = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True, index=True)
    raw_metadata = Column(JSONB, nullable=True)

    def get_summary(self, language: str = "en") -> str:
        if language == "ru" and self.summary_ru:
            return self.summary_ru
        if language == "uz" and self.summary_uz:
            return self.summary_uz
        return self.summary_en or ""


class DoctorEBPreferences(Base):
    """
    Doctor specialty/digest preferences for EB feed personalization.
    If not set, defaults to doctor.specialty field.
    """

    __tablename__ = "doctor_eb_preferences"

    id = Column(Integer, primary_key=True, autoincrement=True)
    doctor_id = Column(
        Integer,
        ForeignKey("doctors.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    specialty = Column(String(100), nullable=True)
    subspecialties = Column(ARRAY(String(100)), nullable=True)
    digest_frequency = Column(String(20), default="weekly")
    include_study_types = Column(ARRAY(String(50)), nullable=True)
    min_evidence_level = Column(String(10), default="B")
    min_sample_size = Column(Integer, default=50)
    notification_channel = Column(String(20), default="push")
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class EBDoctorUpdate(Base):
    """
    Audit trail: which evidence was delivered to which doctor, when.
    Prevents duplicate delivery. Tracks engagement (read_at, expanded_at).
    """

    __tablename__ = "eb_doctor_updates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    doctor_id = Column(
        Integer, ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_id = Column(
        Integer, ForeignKey("eb_evidence_store.id", ondelete="CASCADE"), nullable=False, index=True
    )
    delivery_type = Column(String(30), nullable=False)
    # digest, urgent_alert, weekly_summary
    notification_id = Column(Integer, nullable=True)
    sent_at = Column(DateTime(timezone=True), server_default=func.now())
    read_at = Column(DateTime(timezone=True), nullable=True)
    expanded_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_eb_doctor_updates_doctor_evidence", "doctor_id", "evidence_id", unique=True),
    )
