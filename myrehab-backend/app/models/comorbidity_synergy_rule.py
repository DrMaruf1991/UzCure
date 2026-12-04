"""
Comorbidity Synergy Rules — v6.1 Table 6
Compound rules when 2-3 conditions interact.
Example: Diabetes+Neuropathy = foot protection + supervised.
No API combines these — this is proprietary clinical logic.
"""

from sqlalchemy import Column, Integer, String, Text, Boolean, ARRAY, UniqueConstraint
from app.db.database import Base


class ComorbiditySynergyRule(Base):
    __tablename__ = "comorbidity_synergy_rules"
    __table_args__ = (
        UniqueConstraint(
            "condition_a_icd10",
            "condition_b_icd10",
            "condition_c_icd10",
            name="uq_comorbidity_conditions",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    condition_a_icd10 = Column(String(10), nullable=False, index=True)
    condition_b_icd10 = Column(String(10), nullable=False, index=True)
    condition_c_icd10 = Column(String(10), nullable=True)
    synergy_effect = Column(Text, nullable=False)
    additional_restrictions = Column(Text, nullable=False)
    excluded_exercise_tags = Column(ARRAY(String), nullable=True)
    required_exercise_tags = Column(ARRAY(String), nullable=True)
    max_session_minutes = Column(Integer, nullable=True)
    max_rpe = Column(Integer, nullable=True)
    evidence_source = Column(String(255), nullable=True)
    version = Column(Integer, default=1)
    is_active = Column(Boolean, default=True)
