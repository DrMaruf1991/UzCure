"""A clinician's review binds exact education text to actual plan evidence."""

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, JSON, func, Index
from app.db.database import Base


class PatientEducationReview(Base):
    __tablename__ = "patient_education_reviews"
    __table_args__ = (Index("ix_education_review_card_latest", "card_id", "id"),)
    id = Column(Integer, primary_key=True)
    card_id = Column(
        Integer, ForeignKey("patient_education_cards.id", ondelete="CASCADE"), nullable=False
    )
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False)
    plan_id = Column(Integer, ForeignKey("rehab_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(String(36), ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    job_edit_count = Column(Integer, nullable=False)
    plan_revision = Column(String(64), nullable=False)
    content_hash = Column(String(64), nullable=False)
    evidence_hash = Column(String(64), nullable=False)
    evidence_ids = Column(JSON, nullable=False)
    reviewer_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    reviewed_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    valid_until = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revoked_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
