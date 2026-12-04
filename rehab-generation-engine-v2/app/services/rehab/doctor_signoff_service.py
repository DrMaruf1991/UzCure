"""
Doctor Signoff Service — v6.1 Layer 10
Handles doctor review actions: approve, reject, edit with override tracking.
"""

import logging
from typing import Dict, List, Optional
from sqlalchemy import and_, exists, select
from sqlalchemy.orm import Session

from app.models.doctor_signoff import DoctorSignoff
from app.services.rehab.evidence_ledger_service import sign_plan

logger = logging.getLogger(__name__)


def create_signoff(
    db: Session,
    plan_id,
    doctor_user_id: int,
    action: str,
    plan_json: Dict,
    edits_made: Optional[Dict] = None,
    edit_rationale: Optional[str] = None,
    yellow_flags_reviewed: Optional[List[str]] = None,
    override_rules: Optional[List[str]] = None,
    override_justification: Optional[str] = None,
    drug_alerts_reviewed: Optional[List[str]] = None,
    drug_alert_actions: Optional[Dict] = None,
) -> DoctorSignoff:
    """
    Record doctor signoff on a plan.
    action: APPROVE, APPROVE_WITH_EDITS, REJECT, ACKNOWLEDGED
    """
    if action not in ("APPROVE", "APPROVE_WITH_EDITS", "REJECT", "ACKNOWLEDGED"):
        raise ValueError(f"Invalid signoff action: {action}")

    plan_hash, _, _ = sign_plan(plan_json)

    signoff = DoctorSignoff(
        plan_id=plan_id,
        doctor_user_id=doctor_user_id,
        action=action,
        edits_made=edits_made,
        edit_rationale=edit_rationale,
        yellow_flags_reviewed=yellow_flags_reviewed,
        override_rules=override_rules,
        override_justification=override_justification,
        drug_alerts_reviewed=drug_alerts_reviewed,
        drug_alert_actions=drug_alert_actions,
        plan_hash_at_signoff=plan_hash,
    )
    db.add(signoff)
    logger.info(f"[Signoff] Doctor {doctor_user_id} -> {action} on plan {plan_id}")
    return signoff


def get_pending_reviews(db: Session, doctor_user_id: int) -> List[Dict]:
    """Get plans requiring this doctor's review (no signoff yet)."""
    from app.models.evidence_ledger import EvidenceLedger

    # Plans requiring review that this doctor has not signed off yet.
    signed_by_doctor_exists = exists(
        select(1).where(
            and_(
                DoctorSignoff.doctor_user_id == doctor_user_id,
                DoctorSignoff.plan_id == EvidenceLedger.plan_id,
            )
        )
    )

    pending = (
        db.query(EvidenceLedger)
        .filter(
            EvidenceLedger.requires_doctor_review.is_(True),
            ~signed_by_doctor_exists,
        )
        .order_by(EvidenceLedger.generated_at.desc())
        .limit(20)
        .all()
    )

    return [
        {
            "plan_id": str(p.plan_id),
            "patient_id": p.patient_id,
            "generated_at": p.generated_at.isoformat() if p.generated_at else None,
            "review_reasons": p.doctor_review_reasons or [],
            "is_fully_compliant": p.is_fully_compliant,
        }
        for p in pending
    ]
