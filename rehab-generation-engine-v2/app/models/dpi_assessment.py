"""
DPI Risk Assessment Model
=========================
Disability Prevention Index - Risk scoring for rehabilitation patients.
Created: v0.8.0
"""

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean, JSON, Numeric

from app.core.encryption import EncryptedText
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.database import Base


class DpiAssessment(Base):
    """DPI Risk Assessment for a patient."""

    __tablename__ = "dpi_assessments"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    assessed_by = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    # DPI Score (0-100, higher = more risk)
    dpi_score = Column(Integer, nullable=False)
    risk_level = Column(String(20), nullable=False)  # low, medium, high, critical

    # Risk Factors (JSON array)
    risk_factors = Column(JSON, nullable=True)

    # Component Scores
    age_risk_score = Column(Integer, default=0)
    mobility_risk_score = Column(Integer, default=0)
    comorbidity_risk_score = Column(Integer, default=0)
    fall_risk_score = Column(Integer, default=0)
    cognitive_risk_score = Column(Integer, default=0)
    social_risk_score = Column(Integer, default=0)
    adherence_risk_score = Column(Integer, default=0)

    # Clinical Data Points
    age = Column(Integer, nullable=True)
    has_falls_history = Column(Boolean, default=False)
    falls_count_last_year = Column(Integer, default=0)
    lives_alone = Column(Boolean, default=False)
    has_cognitive_decline = Column(Boolean, default=False)
    comorbidity_count = Column(Integer, default=0)
    mobility_level = Column(String(50), nullable=True)

    # Adherence metrics
    adherence_rate = Column(Numeric(5, 2), nullable=True)

    # Trend
    trend = Column(String(20), default="stable")  # improving, stable, declining
    previous_score = Column(Integer, nullable=True)

    # Notes
    clinical_notes = Column(EncryptedText, nullable=True)  # PHI: encrypted at rest
    recommended_interventions = Column(JSON, nullable=True)

    # Timestamps
    assessment_date = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    patient = relationship("Patient", backref="dpi_assessments")
    assessor = relationship("User", foreign_keys=[assessed_by])

    # S9 (P2, 2026-10-11): calculate_risk_level (80/60/40 cut-offs) and
    # calculate_dpi_score (age, falls, living alone, cognition, comorbidity,
    # mobility and adherence weighted into a risk score) were a hardcoded clinical
    # risk rule with no caller (retired_clinical_rules retired its endpoint). Deleted;
    # a stored row's columns stay readable.
