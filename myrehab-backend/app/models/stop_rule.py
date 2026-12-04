"""
Stop Rules — v6.1 Table 16
Patient-facing stop instructions with caregiver + emergency support.
Trilingual (en/ru/uz). Emergency number: 103 for Tashkent.
"""

from sqlalchemy import Column, Integer, String, Text, Boolean, ARRAY
from app.db.database import Base


class StopRule(Base):
    __tablename__ = "stop_rules"

    id = Column(Integer, primary_key=True, index=True)
    rule_code = Column(String(20), nullable=False, unique=True, index=True)
    applies_to_exercise_tags = Column(ARRAY(String), nullable=True)
    applies_to_conditions = Column(ARRAY(String), nullable=True)
    severity = Column(String(10), nullable=False)  # YELLOW, ORANGE, RED
    trigger_description_en = Column(Text, nullable=False)
    trigger_description_ru = Column(Text, nullable=True)
    trigger_description_uz = Column(Text, nullable=True)
    patient_instruction_en = Column(Text, nullable=False)
    patient_instruction_ru = Column(Text, nullable=True)
    patient_instruction_uz = Column(Text, nullable=True)
    caregiver_instruction_en = Column(Text, nullable=True)
    caregiver_instruction_ru = Column(Text, nullable=True)
    caregiver_instruction_uz = Column(Text, nullable=True)
    emergency_number = Column(String(20), nullable=True)  # 103 for Tashkent
    auto_notify_doctor = Column(Boolean, default=False)
    auto_pause_plan = Column(Boolean, default=False)
    evidence_source = Column(String(255), nullable=True)
    version = Column(Integer, default=1)
    is_active = Column(Boolean, default=True)
