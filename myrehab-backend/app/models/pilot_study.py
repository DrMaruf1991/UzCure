"""
Pilot Study Model (NEW - Audit Recommendation)
===============================================
For clinical trials and MOH pilot programs.
Enables data segregation for research vs routine care.
"""

from sqlalchemy import Column, Integer, String, DateTime, Text, JSON
from sqlalchemy.sql import func

from app.db.database import Base


class PilotStudy(Base):
    __tablename__ = "pilot_studies"

    id = Column(Integer, primary_key=True, index=True)

    pilot_id = Column(String(100), unique=True, nullable=False, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)

    study_type = Column(String(50), nullable=True)
    cohorts = Column(JSON, nullable=True)

    target_enrollment = Column(Integer, nullable=True)
    current_enrollment = Column(Integer, default=0)

    start_date = Column(DateTime(timezone=True), nullable=True)
    end_date = Column(DateTime(timezone=True), nullable=True)

    status = Column(String(30), default="planning", index=True)

    principal_investigator = Column(String(200), nullable=True)
    ethics_approval_id = Column(String(100), nullable=True)
    ethics_approval_date = Column(DateTime(timezone=True), nullable=True)
    sponsor = Column(String(200), nullable=True)

    protocol_ids = Column(JSON, nullable=True)
    inclusion_criteria = Column(JSON, nullable=True)
    exclusion_criteria = Column(JSON, nullable=True)
    primary_outcomes = Column(JSON, nullable=True)
    secondary_outcomes = Column(JSON, nullable=True)

    data_collection_strictness = Column(String(20), default="high")
    required_assessments = Column(JSON, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<PilotStudy(id={self.id}, pilot_id={self.pilot_id}, status={self.status})>"
