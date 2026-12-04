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

    @staticmethod
    def calculate_risk_level(score: int) -> str:
        if score >= 80:
            return "critical"
        elif score >= 60:
            return "high"
        elif score >= 40:
            return "medium"
        return "low"

    @staticmethod
    def calculate_dpi_score(
        age: int,
        falls_history: bool,
        falls_count: int,
        lives_alone: bool,
        cognitive_decline: bool,
        comorbidity_count: int,
        mobility_level: str,
        adherence_rate: float,
    ) -> tuple:
        """Calculate DPI score and component scores."""
        risk_factors = []

        # Age risk (0-20 points)
        age_risk = 0
        if age >= 75:
            age_risk = 20
            risk_factors.append("Age > 75")
        elif age >= 70:
            age_risk = 15
            risk_factors.append("Age > 70")
        elif age >= 65:
            age_risk = 10
            risk_factors.append("Age > 65")

        # Fall risk (0-25 points)
        fall_risk = 0
        if falls_history:
            fall_risk += 10
            risk_factors.append("Falls history")
        if falls_count >= 2:
            fall_risk += 15
            risk_factors.append(f"Multiple falls ({falls_count})")
        elif falls_count == 1:
            fall_risk += 8

        # Social risk (0-15 points)
        social_risk = 0
        if lives_alone:
            social_risk = 15
            risk_factors.append("Lives alone")

        # Cognitive risk (0-15 points)
        cognitive_risk = 0
        if cognitive_decline:
            cognitive_risk = 15
            risk_factors.append("Cognitive decline")

        # Comorbidity risk (0-15 points)
        comorbidity_risk = min(comorbidity_count * 3, 15)
        if comorbidity_count >= 3:
            risk_factors.append(f"Multiple comorbidities ({comorbidity_count})")

        # Mobility risk (0-10 points)
        mobility_risk = 0
        mobility_scores = {
            "bedbound": 10,
            "wheelchair": 8,
            "walker": 6,
            "cane": 4,
            "limited": 3,
            "independent": 0,
        }
        mobility_risk = mobility_scores.get(mobility_level, 0)
        if mobility_level in ["bedbound", "wheelchair", "walker"]:
            risk_factors.append(f"Low mobility ({mobility_level})")

        # Adherence risk (0-10 points - inverted)
        adherence_risk = 0
        if adherence_rate is not None:
            if adherence_rate < 50:
                adherence_risk = 10
                risk_factors.append("Low adherence (<50%)")
            elif adherence_rate < 70:
                adherence_risk = 6
                risk_factors.append("Moderate adherence (<70%)")
            elif adherence_rate < 80:
                adherence_risk = 3

        total_score = (
            age_risk
            + fall_risk
            + social_risk
            + cognitive_risk
            + comorbidity_risk
            + mobility_risk
            + adherence_risk
        )

        # Cap at 100
        total_score = min(total_score, 100)

        return (
            total_score,
            risk_factors,
            {
                "age": age_risk,
                "fall": fall_risk,
                "social": social_risk,
                "cognitive": cognitive_risk,
                "comorbidity": comorbidity_risk,
                "mobility": mobility_risk,
                "adherence": adherence_risk,
            },
        )
