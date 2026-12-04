"""
Safety Rules — DB-backed clinical red-flag registry (admin-managed via
/admin/registry/safety-rules). This is the authoritative, in-registry home for
any deterministic safety rule: rules live as data here, never hardcoded in a
service. (The legacy hardcoded RED_FLAG_RULES engine in services/rehab/safety_gate.py
was orphaned — never wired into the live approval path, which relies on the LLM's
evidence-grounded red-flag content plus run_safety_check escalation and mandatory
doctor review — and was removed; this table is where such rules belong if added.)
"""

from sqlalchemy import Column, Integer, String, Text, DateTime, JSON, Boolean
from sqlalchemy.sql import func
from app.db.database import Base


class SafetyRule(Base):
    __tablename__ = "safety_rules"

    id = Column(Integer, primary_key=True, index=True)

    # Identity
    rule_code = Column(String(100), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)

    # Detection
    triggers = Column(JSON, nullable=False)  # ["bladder dysfunction", "saddle anesthesia"]
    verdict = Column(String(20), nullable=False)  # BLOCK, RESTRICT, OK
    severity = Column(String(20), nullable=False)  # CRITICAL, HIGH, MODERATE

    # Response
    escalation = Column(Text, nullable=False)  # What to tell the doctor
    source = Column(String(300), nullable=True)  # IFOMPT 2020, AHA/ASA 2019

    # Control
    version = Column(String(20), default="1.0.0")
    is_active = Column(Boolean, default=True)
    can_be_removed = Column(Boolean, default=False)  # Locked rules cannot be deleted
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
