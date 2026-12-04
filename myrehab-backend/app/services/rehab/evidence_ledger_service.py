"""
Evidence Ledger Service — v6.1 Layer 9
HMAC-SHA256 signed, immutable evidence record for every generated plan.
Key rotation supported via signing_key_version.
"""

import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional
from sqlalchemy.orm import Session

from app.models.evidence_ledger import EvidenceLedger
from app.models.plan_item_evidence import PlanItemEvidence
from app.models.plan_lineage import PlanLineage
from app.models.plan_expiration import PlanExpiration

logger = logging.getLogger(__name__)

# Signing keys are loaded exclusively from Settings (which enforces presence via
# validation). No hardcoded defaults — boss directive: all secrets from .env only.
from app.core.config import settings as _settings

_SIGNING_KEYS: Dict[int, str] = {1: _settings.MYREHAB_SIGNING_KEY_V1}
if _settings.MYREHAB_SIGNING_KEY_V2:
    _SIGNING_KEYS[2] = _settings.MYREHAB_SIGNING_KEY_V2


def _get_key(version: int = 1) -> str:
    key = _SIGNING_KEYS.get(version)
    if not key:
        raise ValueError(f"No signing key for version {version}")
    return key


def sign_plan(plan_json: Dict, key_version: int = 1) -> tuple:
    """
    Sign a plan with HMAC-SHA256.
    Returns (plan_hash, signature, key_version).
    """
    server_key = _get_key(key_version)
    canonical = json.dumps(plan_json, sort_keys=True, separators=(",", ":"))
    plan_hash = hashlib.sha256(canonical.encode()).hexdigest()
    signature = hmac.new(server_key.encode(), plan_hash.encode(), hashlib.sha256).hexdigest()
    return plan_hash, signature, key_version


def verify_plan(plan_json: Dict, stored_hash: str, stored_sig: str, key_version: int = 1) -> bool:
    """Verify plan integrity against stored hash and signature."""
    plan_hash, sig, _ = sign_plan(plan_json, key_version)
    return plan_hash == stored_hash and hmac.compare_digest(sig, stored_sig)


def create_ledger_entry(
    db: Session,
    patient_id: int,
    plan_json: Dict,
    fortress_output: Dict,
    drug_verification: Dict,
    resolved_drugs: List[Dict],
    safety_rules_fired: List[str],
    guideline_pack_ids: List[str],
    llm_metadata: Optional[Dict] = None,
    previous_plan_id: Optional[str] = None,
    consent_id: Optional[int] = None,
    pubmed_audit: Optional[Dict] = None,  # P10-FIX: store pubmed_queries in ledger
) -> EvidenceLedger:
    """
    Create an immutable evidence ledger entry for a generated plan.
    Signs the plan and stores the complete evidence chain.
    """
    plan_id = uuid.uuid4()
    plan_hash, signature, key_version = sign_plan(plan_json)

    # Classify drugs
    unresolved = [
        d.get("original_input", "")
        for d in resolved_drugs
        if d.get("resolution_status") == "UNRESOLVED"
    ]
    us_available = [d.get("ingredient", "") for d in resolved_drugs if d.get("us_data_available")]
    non_us_atc = [
        d.get("ingredient", "")
        for d in resolved_drugs
        if d.get("resolution_status") == "RESOLVED_NO_RXCUI"
    ]
    drug_classes = [d.get("atc_code", "")[:3] for d in resolved_drugs if d.get("atc_code")]

    # Extract exercise tracking
    # P0-2 FIX: traverse actual plan schema (rehabilitation_plan.phases[].exercises[])
    prescribed_ids = []
    for phase in plan_json.get("rehabilitation_plan", {}).get("phases", []):
        for ex in phase.get("exercises", []):
            eid = ex.get("exercise_id")
            if eid:
                prescribed_ids.append(eid)
    removed_ids = fortress_output.get("exercises_removed", [])
    gaps = fortress_output.get("evidence_flags", [])

    llm = llm_metadata or {}

    entry = EvidenceLedger(
        plan_id=plan_id,
        patient_id=patient_id,
        previous_plan_id=previous_plan_id,
        guideline_pack_ids=guideline_pack_ids or [],
        safety_rules_fired=safety_rules_fired or [],
        drug_verification=drug_verification,
        drug_classes_checked=drug_classes,
        unresolved_drugs=unresolved,
        us_api_available_drugs=us_available,
        non_us_drugs_atc_only=non_us_atc,
        exercise_ids_prescribed=prescribed_ids,
        exercises_removed_by_fortress=removed_ids,
        registry_gaps_detected=gaps,
        llm_provider=llm.get("provider"),
        llm_model_version=llm.get("model_version"),
        llm_prompt_hash=llm.get("prompt_hash"),
        llm_response_hash=llm.get("response_hash"),
        llm_tokens_used=llm.get("tokens_used"),
        llm_cost_usd=llm.get("cost_usd"),
        fortress_results=fortress_output,
        constraint_violations=fortress_output.get("constraint_violations", []),
        violation_count=fortress_output.get("violation_summary", {}).get("total", 0),
        worst_violation_severity=(
            "RED"
            if fortress_output.get("violation_summary", {}).get("by_severity", {}).get("RED", 0) > 0
            else "ORANGE"
            if fortress_output.get("violation_summary", {}).get("by_severity", {}).get("ORANGE", 0)
            > 0
            else "YELLOW"
            if fortress_output.get("violation_summary", {}).get("by_severity", {}).get("YELLOW", 0)
            > 0
            else None
        ),
        overall_evidence_tier=fortress_output.get("overall_evidence_tier"),
        is_fully_compliant=fortress_output.get("is_fully_compliant", False),
        requires_doctor_review=fortress_output.get("requires_doctor_review", False),
        doctor_review_reasons=fortress_output.get("doctor_review_reasons", []),
        plan_hash=plan_hash,
        ledger_signature=signature,
        signing_key_version=key_version,
        system_degradation_flags=fortress_output.get("system_degradation_flags", []),
        ai_disclosure_shown=True,
        patient_consent_id=consent_id,
        pubmed_queries=pubmed_audit,  # P10b-FIX: populate pubmed_queries field
    )

    db.add(entry)
    db.flush()  # Get plan_id assigned

    logger.info(
        f"[Ledger] Created entry for plan {plan_id}, patient {patient_id}, "
        f"compliant={entry.is_fully_compliant}"
    )
    return entry


def create_plan_item_evidence(
    db: Session,
    plan_id: uuid.UUID,
    plan_items: List[Dict],
    fortress_output: Dict,
) -> List[PlanItemEvidence]:
    """Create per-item evidence records linking each exercise to its evidence chain."""
    records = []
    for item in plan_items:
        if item.get("item_type") not in ("exercise", "education"):
            continue

        evidence = item.get("evidence", {})
        ex_id = item.get("exercise_id")

        record = PlanItemEvidence(
            plan_id=plan_id,
            item_id=uuid.uuid4(),
            item_type=item.get("item_type", "exercise"),
            exercise_id=ex_id,
            laterality=item.get("laterality"),
            pack_id=evidence.get("pack_id") if isinstance(evidence, dict) else None,
            chunk_ids=evidence.get("chunk_ids") if isinstance(evidence, dict) else None,
            evidence_tier=evidence.get("evidence_tier", 4) if isinstance(evidence, dict) else 4,
            safety_rules_applied=[
                m.get("rule_id", "") for m in item.get("safety_modifications", [])
            ],
            drug_modifications_applied=[
                m.get("drug_class", "") for m in item.get("drug_modifications", [])
            ],
            dose_assigned=item.get("dose"),
            dose_envelope_from_registry=item.get("dose_envelope_from_registry"),
            fortress_v2_registry=True,  # passed V2 if still in list
            fortress_v3_dose=ex_id
            not in [c.get("exercise_id") for c in fortress_output.get("exercises_clamped", [])],
            fortress_v4_contra=True,
            fortress_v5_drug=True,
            fortress_v7_evidence=ex_id not in fortress_output.get("evidence_flags", []),
        )
        db.add(record)
        records.append(record)

    return records


def create_plan_lineage(
    db: Session,
    patient_id: int,
    plan_id: uuid.UUID,
    reason: str,
    phase: str = "",
    previous_plan_id: Optional[uuid.UUID] = None,
    improvements: Optional[Dict] = None,
    drug_changes: Optional[Dict] = None,
) -> PlanLineage:
    """Track plan-to-plan evolution."""
    # Get next sequence number
    last = (
        db.query(PlanLineage)
        .filter(PlanLineage.patient_id == patient_id)
        .order_by(PlanLineage.sequence_number.desc())
        .first()
    )
    seq = (last.sequence_number + 1) if last else 1

    lineage = PlanLineage(
        patient_id=patient_id,
        plan_id=plan_id,
        sequence_number=seq,
        phase_at_generation=phase,
        previous_plan_id=previous_plan_id,
        reason=reason,
        improvements_from_previous=improvements,
        drug_changes_from_previous=drug_changes,
    )
    db.add(lineage)
    return lineage


def create_plan_expiration(
    db: Session,
    plan_id: uuid.UUID,
    patient_id: int,
    phase_duration_days: int,
) -> PlanExpiration:
    """Set plan expiration for lifecycle management."""
    from datetime import timedelta

    expires = datetime.now(timezone.utc) + timedelta(days=phase_duration_days)

    exp = PlanExpiration(
        plan_id=plan_id,
        patient_id=patient_id,
        phase_duration_days=phase_duration_days,
        expires_at=expires,
    )
    db.add(exp)
    return exp
