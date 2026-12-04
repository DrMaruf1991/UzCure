"""
Exercise Contradiction Rule -- v3.0 Layer 4b
35 initial contradiction pairs covering biomechanical conflicts.
Source: ACSM Guidelines (11th ed.), Kisner & Colby (7th ed.)
Evidence: Cools et al. (2016) PMID:26926573
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, Boolean, DateTime, Text, Index
from sqlalchemy.dialects.postgresql import UUID
from app.db.database import Base


class ContradictionRule(Base):
    __tablename__ = "contradiction_rules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    exercise_a_pattern = Column(String(100), nullable=False)
    exercise_b_pattern = Column(String(100), nullable=False)
    match_type = Column(String(20), nullable=False, default="tag")
    contradiction_type = Column(String(30), nullable=False)
    severity = Column(String(10), nullable=False)
    rationale = Column(Text, nullable=False)
    risk_description = Column(Text, nullable=False)
    resolution_strategy = Column(String(30), nullable=False, default="remove_one")
    preferred_exercise = Column(String(10), nullable=True)
    separation_hours = Column(Integer, nullable=True)
    applies_to_specialties = Column(Text, nullable=True)
    applies_to_phases = Column(Text, nullable=True)
    condition_context = Column(String(100), nullable=True)
    evidence_source = Column(Text, nullable=False)
    evidence_level = Column(String(1), default="B")
    is_active = Column(Boolean, default=True)
    version = Column(Integer, default=1)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_contradiction_pair", "exercise_a_pattern", "exercise_b_pattern", unique=True),
        Index("ix_contradiction_severity", "severity"),
    )

    def to_dict(self):
        return {
            "id": str(self.id),
            "exercise_a_pattern": self.exercise_a_pattern,
            "exercise_b_pattern": self.exercise_b_pattern,
            "match_type": self.match_type,
            "contradiction_type": self.contradiction_type,
            "severity": self.severity,
            "rationale": self.rationale,
            "risk_description": self.risk_description,
            "resolution_strategy": self.resolution_strategy,
            "preferred_exercise": self.preferred_exercise,
            "applies_to_specialties": self.applies_to_specialties,
            "applies_to_phases": self.applies_to_phases,
            "evidence_source": self.evidence_source,
        }
