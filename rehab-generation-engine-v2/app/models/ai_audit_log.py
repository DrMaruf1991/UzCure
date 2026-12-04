"""
AI Audit Trail Model - FDA/CE Compliant
========================================
Persistent audit trail for all AI decisions.
CRITICAL: This replaces the in-memory _logs list.
"""

from sqlalchemy import Column, ForeignKey, Integer, String, DateTime, Text, JSON, Index, Numeric
from sqlalchemy.sql import func

from app.db.database import Base


class AIAuditLog(Base):
    """
    FDA 21 CFR Part 11 compliant audit trail for AI decisions.

    Every AI-generated plan, modification, or recommendation is logged
    with full traceability for regulatory audits.
    """

    __tablename__ = "ai_audit_logs"

    id = Column(Integer, primary_key=True, index=True)

    # ===== IDENTIFICATION =====
    audit_id = Column(String(36), unique=True, nullable=False, index=True)
    # UUID for external reference

    # ===== TIMING =====
    timestamp = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    # ===== ACTION DETAILS =====
    action_type = Column(String(50), nullable=False, index=True)
    # "plan_generation", "plan_modification", "exercise_recommendation",
    # "safety_check", "contraindication_alert", "phase_progression"

    # ===== ACTORS =====
    patient_id = Column(Integer, nullable=True, index=True)
    doctor_id = Column(Integer, nullable=True, index=True)
    user_id = Column(Integer, nullable=True, index=True)
    # Who triggered the action
    # Tenant. v106 created this column with server default 1 and the FK, but the
    # model never declared it, so SQLAlchemy omitted it from every INSERT and each
    # row was stored as clinic 1 -- another tenant's, or refused by the FK (and the
    # row lost) where clinic 1 does not exist. Declared so a writer names its clinic;
    # a writer that passes none still gets the column default, as before.
    clinic_id = Column(
        Integer,
        ForeignKey("clinics.id", name="ai_audit_logs_clinic_id_fkey"),
        nullable=True,
        index=True,
    )

    # ===== INPUT =====
    input_hash = Column(String(64), nullable=True)
    # SHA256 of input for deduplication/verification
    input_summary = Column(Text, nullable=True)
    # Truncated/anonymized input summary (no PHI in plain text)
    input_data = Column(JSON, nullable=True)
    # Full input (encrypted in production)

    # ===== OUTPUT =====
    output_hash = Column(String(64), nullable=True)
    output_summary = Column(Text, nullable=True)
    output_data = Column(JSON, nullable=True)

    # ===== AI MODEL INFO =====
    model_name = Column(String(100), nullable=True)
    model_version = Column(String(50), nullable=True)
    engine_version = Column(String(20), nullable=True)

    # ===== PERFORMANCE =====
    tokens_used = Column(Integer, nullable=True)
    latency_seconds = Column(Numeric(8, 3), nullable=True)
    cost_usd = Column(Numeric(10, 6), nullable=True)
    cache_hit = Column(String(10), default="false")
    # "true", "false"

    # ===== SAFETY =====
    safety_flags = Column(JSON, nullable=True)
    # Any warnings, contraindications detected
    requires_review = Column(String(10), default="false")
    reviewed_by_id = Column(Integer, nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)

    # ===== OUTCOME =====
    status = Column(String(20), default="completed", index=True)
    # "completed", "failed", "rejected", "pending_review"
    error_message = Column(Text, nullable=True)

    # ===== METADATA =====
    client_ip = Column(String(45), nullable=True)
    user_agent = Column(String(500), nullable=True)
    session_id = Column(String(100), nullable=True)

    # ===== TAMPER-EVIDENT HASH CHAIN (see app/services/audit_chain.py) =====
    # record_hash: SHA-256 over this row's canonical content + prev_hash.
    # prev_hash:   the record_hash of the row before this one (GENESIS for the
    #              first chained row). UNIQUE so two concurrent inserts cannot
    #              both chain off the same parent — a fork is physically
    #              impossible; a collision becomes an IntegrityError that the
    #              writer retries. Both NULL for pre-chain-era / fail-open rows.
    record_hash = Column(String(64), nullable=True)
    prev_hash = Column(String(64), unique=True, nullable=True, index=True)

    # ===== TIMESTAMPS =====
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # ===== INDEXES for audit queries =====
    __table_args__ = (
        Index("ix_audit_patient_time", "patient_id", "timestamp"),
        Index("ix_audit_doctor_time", "doctor_id", "timestamp"),
        Index("ix_audit_action_time", "action_type", "timestamp"),
        Index("ix_audit_status_review", "status", "requires_review"),
    )

    def __repr__(self):
        return f"<AIAuditLog(id={self.id}, action={self.action_type}, patient={self.patient_id})>"

    def to_dict(self) -> dict:
        """Export for API responses."""
        return {
            "audit_id": self.audit_id,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "action_type": self.action_type,
            "patient_id": self.patient_id,
            "doctor_id": self.doctor_id,
            "model_name": self.model_name,
            "engine_version": self.engine_version,
            "status": self.status,
            "requires_review": self.requires_review == "true",
            "latency_seconds": self.latency_seconds,
        }
