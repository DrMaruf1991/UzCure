"""
Fortress-Path Audit Log — v6.1+ (2026-04-22)

Tracks when and why the verification-fortress substituted or rejected
an LLM-generated exercise. Used for FDA SaMD audit-trail compliance
and for prioritising registry-gap backfill (via registry_gap_tracker).

Formerly joined to ``safe_fallback_library``; that canned library was
removed 2026-04-22 because it violated the "plan must be individualized
per patient" architecture directive. The ``fallback_id`` column is now
a free-text identifier for whichever registry entry or LLM-generated
fortress substitution fired (e.g. the registry ``exercise_id``).

TODO: rename table to ``fortress_audit_log`` in the next Alembic pass.
"""

from sqlalchemy import Column, Integer, String, DateTime, ARRAY, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from app.db.database import Base


class SafeFallbackUsedLog(Base):
    __tablename__ = "safe_fallback_used_log"

    id = Column(Integer, primary_key=True, index=True)
    plan_id = Column(
        UUID(as_uuid=True), ForeignKey("evidence_ledger.plan_id"), nullable=False, index=True
    )
    patient_id = Column(Integer, nullable=False, index=True)
    # 2026-04-22: FK to safe_fallback_library removed (table dropped).
    # Column kept as free-text identifier for audit continuity.
    fallback_id = Column(String(40), nullable=False, index=True)
    reason = Column(String(50), nullable=False)  # e.g. fortress_safe_fallback, contra_rule_FR-XXX
    condition_icd10 = Column(String(10), nullable=True)
    phase = Column(String(30), nullable=True)
    exercises_attempted = Column(Integer, nullable=True)
    exercises_excluded_by = Column(ARRAY(String), nullable=True)  # ['CONTRA','DRUG','ALLERGY','WB']
    created_at = Column(DateTime(timezone=True), server_default=func.now())
