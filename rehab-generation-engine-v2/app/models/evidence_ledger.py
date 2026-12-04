"""
Evidence Ledger — v6.1 Table 19 (IMMUTABLE)
HMAC-SHA256 signed, append-only audit trail for every generated plan.
Immutability enforced via DB trigger (added in migration).
v6.1: drug_verification JSONB inline, non-US drug tracking fields added.
"""

from sqlalchemy import Column, ForeignKey, Integer, String, Boolean, DateTime, JSON, ARRAY, Numeric, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
import uuid
from app.db.database import Base


class EvidenceLedger(Base):
    __tablename__ = "evidence_ledger"
    __table_args__ = (
        Index("ix_evidence_ledger_patient_generated_at", "patient_id", "generated_at"),
        Index("ix_evidence_ledger_review_generated_at", "requires_doctor_review", "generated_at"),
    )

    plan_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(Integer, nullable=False, index=True)
    # Tenant (ledger DD-7/OM-31). Migration v946 added this column with its FK
    # and index and left existing rows NULL on purpose (_BACKFILL_BLOCKED: the
    # immutability trigger forbids UPDATE), stating that new rows must carry it
    # at INSERT. The model never declared it, so SQLAlchemy omitted it from every
    # INSERT and every engine row was written with clinic_id NULL, the same drift
    # llm_usage_logs.clinic_id had. Declared here so each new row names its clinic.
    clinic_id = Column(Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True)
    plan_version = Column(Integer, default=1)
    previous_plan_id = Column(UUID(as_uuid=True), nullable=True)
    generated_at = Column(DateTime(timezone=True), server_default=func.now())
    timezone = Column(String(50), default="Asia/Tashkent")

    # Evidence chain
    guideline_pack_ids = Column(ARRAY(String), nullable=False)
    safety_rules_fired = Column(ARRAY(String), nullable=False)

    # Drug verification (v6.1: DrugVerificationReport inline)
    drug_verification = Column(JSON, nullable=False)
    drug_classes_checked = Column(ARRAY(String), nullable=True)
    unresolved_drugs = Column(ARRAY(String), nullable=True)
    us_api_available_drugs = Column(ARRAY(String), nullable=True)
    non_us_drugs_atc_only = Column(ARRAY(String), nullable=True)

    # Exercise tracking
    exercise_ids_prescribed = Column(ARRAY(String), nullable=True)
    exercises_removed_by_fortress = Column(ARRAY(String), nullable=True)
    registry_gaps_detected = Column(ARRAY(String), nullable=True)

    # LLM metadata
    llm_provider = Column(String(50), nullable=True)
    llm_model_version = Column(String(50), nullable=True)
    llm_prompt_hash = Column(String(64), nullable=True)
    llm_response_hash = Column(String(64), nullable=True)
    llm_tokens_used = Column(Integer, nullable=True)
    llm_cost_usd = Column(Numeric(6, 4), nullable=True)

    # Fortress verification
    fortress_results = Column(JSON, nullable=True)
    overall_evidence_tier = Column(Integer, nullable=True)
    is_fully_compliant = Column(Boolean, nullable=False)
    requires_doctor_review = Column(Boolean, default=False)
    doctor_review_reasons = Column(ARRAY(String), nullable=True)

    # Integrity
    plan_hash = Column(String(64), nullable=False)
    ledger_signature = Column(String(128), nullable=False)
    signing_key_version = Column(Integer, default=1)

    # v3.0: Evidence quality tracking
    pubmed_queries = Column(JSON, nullable=True)  # Full SearchAuditRecord list
    confidence_scores = Column(JSON, nullable=True)  # Per-exercise confidence breakdown
    delivery_decision = Column(
        String(20), nullable=True
    )  # AUTO_DELIVER, REVIEW_REQUIRED, WITHHELD, REJECTED
    evidence_grade = Column(String(5), nullable=True)  # A, B, C, U
    normalized_confidence = Column(Numeric(4, 3), nullable=True)  # 0.000 to 1.000

    # v3.0: Hash chain for tamper detection
    previous_plan_hash = Column(String(64), nullable=True)  # Links to previous plan's hash
    chain_position = Column(Integer, nullable=True)  # Sequential position in patient chain

    # System state
    api_sources_used = Column(JSON, nullable=True)
    system_degradation_flags = Column(ARRAY(String), nullable=True)

    # === Constraint Violation Audit Trail ===
    constraint_violations = Column(JSON, nullable=True)  # Structured violation events from Fortress
    pgx_alerts = Column(JSON, nullable=True)  # Pharmacogenomic advisories/restrictions
    violation_count = Column(Integer, default=0)  # Quick filter: plans with violations
    worst_violation_severity = Column(
        String(10), nullable=True
    )  # RED/ORANGE/YELLOW for quick triage
    table_versions_used = Column(JSON, nullable=True)
    ai_disclosure_shown = Column(Boolean, default=True)
    patient_consent_id = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    # Set once by a right-to-erasure: the clinical columns were emptied in place
    # and the integrity columns kept (app/db/ledger_erasure.py, v1150).
    erased_at = Column(DateTime(timezone=True), nullable=True)
