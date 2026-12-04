"""
LLM Usage Log — Track every AI API call for cost governance.
"""

from sqlalchemy import BigInteger, Column, ForeignKey, Integer, String, DateTime, Text, Boolean, Numeric, Index, CheckConstraint
from sqlalchemy.sql import func
from app.db.database import Base


class LLMUsageLog(Base):
    __tablename__ = "llm_usage_logs"
    __table_args__ = (
        Index("uq_llm_usage_physical_call", "physical_call_id", unique=True),
        CheckConstraint("usage_basis IS NULL OR usage_basis IN ('provider_reported', 'reserved_estimate', 'unknown')", name="ck_llm_usage_basis"),
    )

    id = Column(Integer, primary_key=True, index=True)
    # Durable physical identity; historical telemetry remains NULL/unlinked.
    physical_call_id = Column(BigInteger, nullable=True)
    # Who
    user_id = Column(Integer, nullable=True, index=True)
    patient_id = Column(Integer, nullable=True, index=True)
    # Tenant. Migration v942 created this column WITH its FK and index, but the
    # model never declared it, so SQLAlchemy omitted it from every INSERT and
    # every usage row ever written has clinic_id NULL. The consequence is not
    # cosmetic: one clinic can exhaust a shared provider credit pool and no
    # query can attribute a dollar of it, because the only spend dimension that
    # exists is `provider`. Declared here so new rows carry it. v1132 gave each
    # historical row with a job its job's clinic; only rows with no job on record
    # stay NULL and are honestly unattributable.
    clinic_id = Column(
        Integer,
        ForeignKey("clinics.id", name="llm_usage_logs_clinic_id_fkey", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # What
    provider = Column(String(50), nullable=False, index=True)  # claude, openai, gemini
    model = Column(String(100), nullable=False)
    endpoint = Column(String(100), nullable=True)  # plan-jobs, drug-oracle, etc.
    # Tokens
    input_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    total_tokens = Column(Integer, default=0)
    # Cost
    estimated_cost_usd = Column(Numeric(10, 6), default=0.0)
    # NULL historical provenance is unknown; cost remains a rate-derived estimate.
    usage_basis = Column(String(24), nullable=True)
    # Performance
    latency_ms = Column(Integer, default=0)
    success = Column(Boolean, default=True)
    error_message = Column(Text, nullable=True)
    # Generation linkage (v1099). Without `job_id` a usage row could not be
    # joined to the generation that paid for it (audit C-C5).
    job_id = Column(String(36), nullable=True, index=True)
    attempt_no = Column(Integer, nullable=True)
    stage = Column(String(40), nullable=True)
    outcome = Column(String(16), nullable=True)
    # Context
    engine_version = Column(String(20), nullable=True)
    failover_chain = Column(Text, nullable=True)  # JSON: ["claude:fail", "openai:success"]
    # Timestamp
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
