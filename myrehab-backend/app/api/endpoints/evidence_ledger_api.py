"""
Evidence Ledger API — v6.1 Endpoints
Immutable ledger queries, plan verification, doctor signoffs.

All endpoints are scoped to the caller's active clinic via
``get_current_clinic_id``. Evidence rows reach back to a ``patient_id`` — we
verify that patient belongs to the caller's clinic before exposing data.
"""

import logging
import uuid as _uuid
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import require_verified_doctor, get_current_clinic_id
from app.api.deps.patient_access import assert_patient_access
from app.models.user import User
from app.models.patient import Patient
from app.models.evidence_ledger import EvidenceLedger
from app.models.plan_item_evidence import PlanItemEvidence
from app.models.plan_lineage import PlanLineage
from app.models.rehab_plan import RehabPlan
from app.services.rehab.doctor_signoff_service import create_signoff, get_pending_reviews

from app.schemas.responses import (
    PatientLedgerResponse,
    PendingReviewsResponse,
    PlanEvidenceResponse,
    PlanLineageResponse,
    SignoffResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter()


class SignoffRequest(BaseModel):
    # Accepts either ledger UUID (string) or RehabPlan integer id as string.
    plan_id: str
    action: str  # APPROVE, APPROVE_WITH_EDITS, REJECT, ACKNOWLEDGED
    plan_json: dict = {}
    edits_made: Optional[dict] = None
    edit_rationale: Optional[str] = None
    override_rules: Optional[List[str]] = None
    override_justification: Optional[str] = None
    drug_alerts_reviewed: Optional[List[str]] = None
    drug_alert_actions: Optional[dict] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _resolve_ledger_entry(
    db: Session, plan_id_input: str, clinic_id: int, current_user: User
) -> Tuple[EvidenceLedger, _uuid.UUID]:
    """Resolve a caller-supplied ``plan_id`` to an EvidenceLedger entry.

    Accepts either:
      * Ledger UUID — direct lookup against ``EvidenceLedger.plan_id``.
      * Integer ``RehabPlan.id`` — resolves via patient/created_at window to
        the most recent matching ledger row.

    Always enforces clinic scope:
      * UUID form: patient tied to the ledger entry must be in ``clinic_id``.
      * Integer form: ``RehabPlan.clinic_id`` must match ``clinic_id``.

    Returns ``(entry, uuid_plan_id)`` or raises HTTPException.
    """
    pid: Optional[_uuid.UUID] = None
    try:
        pid = _uuid.UUID(plan_id_input)
    except (ValueError, AttributeError, TypeError):
        pid = None

    if pid is not None:
        entry = db.query(EvidenceLedger).filter(EvidenceLedger.plan_id == pid).first()
        if not entry:
            raise HTTPException(status_code=404, detail="Plan not found in ledger")
        assert_patient_access(db, current_user, entry.patient_id, clinic_id)
        return entry, entry.plan_id

    # Fallback: integer RehabPlan.id
    try:
        rehab_plan_id = int(plan_id_input)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400,
            detail="plan_id must be a ledger UUID or RehabPlan integer id",
        )

    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == rehab_plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found")

    ledger_query = db.query(EvidenceLedger).filter(EvidenceLedger.patient_id == plan.patient_id)
    if plan.created_at is not None:
        # Ledger entries are written moments before the plan is saved. Cap the
        # window to 30 minutes so we don't grab an unrelated earlier entry.
        window_end = plan.created_at + timedelta(minutes=30)
        ledger_query = ledger_query.filter(EvidenceLedger.generated_at <= window_end)
    entry = ledger_query.order_by(EvidenceLedger.generated_at.desc()).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Plan not found in ledger")
    assert_patient_access(db, current_user, entry.patient_id, clinic_id)
    return entry, entry.plan_id


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/patient/{patient_id}", response_model=PatientLedgerResponse)
def get_patient_ledger(
    patient_id: int,
    limit: int = Query(default=10, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get evidence ledger entries for a patient (newest first).

    Access is per-patient: admin (any), doctor (active assignment), clinic_admin
    (same clinic), plus audited cross-clinic read grants — via the canonical
    ``assert_patient_access`` guard.
    """
    assert_patient_access(db, current_user, patient_id, clinic_id)

    entries = (
        db.query(EvidenceLedger)
        .filter(EvidenceLedger.patient_id == patient_id)
        .order_by(EvidenceLedger.generated_at.desc())
        .limit(limit)
        .all()
    )

    return {
        "patient_id": patient_id,
        "entries": [
            {
                "plan_id": str(e.plan_id),
                "generated_at": e.generated_at.isoformat() if e.generated_at else None,
                "is_fully_compliant": e.is_fully_compliant,
                "requires_doctor_review": e.requires_doctor_review,
                "doctor_review_reasons": e.doctor_review_reasons,
                "guideline_pack_ids": e.guideline_pack_ids,
                "safety_rules_fired": e.safety_rules_fired,
                "exercise_ids_prescribed": e.exercise_ids_prescribed,
                "exercises_removed_by_fortress": e.exercises_removed_by_fortress,
                "unresolved_drugs": e.unresolved_drugs,
                "overall_evidence_tier": e.overall_evidence_tier,
                "constraint_violations": e.constraint_violations,
                "violation_count": e.violation_count,
                "worst_violation_severity": e.worst_violation_severity,
            }
            for e in entries
        ],
        "total": len(entries),
    }


@router.get("/plan/{plan_id}", response_model=PlanEvidenceResponse)
def get_plan_evidence(
    plan_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get full evidence chain for a specific plan. Clinic-scoped.

    ``plan_id`` accepts either a ledger UUID or a ``RehabPlan`` integer id.
    """
    entry, pid = _resolve_ledger_entry(db, plan_id, clinic_id, current_user)

    items = db.query(PlanItemEvidence).filter(PlanItemEvidence.plan_id == pid).all()

    return {
        "plan_id": str(pid),
        "ledger": {
            "patient_id": entry.patient_id,
            "generated_at": entry.generated_at.isoformat() if entry.generated_at else None,
            "is_fully_compliant": entry.is_fully_compliant,
            "drug_verification": entry.drug_verification,
            "fortress_results": entry.fortress_results,
            "guideline_pack_ids": entry.guideline_pack_ids,
            "plan_hash": entry.plan_hash,
            "signing_key_version": entry.signing_key_version,
        },
        "items": [
            {
                "item_id": str(i.item_id),
                "exercise_id": i.exercise_id,
                "evidence_tier": i.evidence_tier,
                "dose_assigned": i.dose_assigned,
                "dose_envelope_from_registry": i.dose_envelope_from_registry,
                "fortress_v2_registry": i.fortress_v2_registry,
                "fortress_v3_dose": i.fortress_v3_dose,
                "fortress_v4_contra": i.fortress_v4_contra,
                "fortress_v5_drug": i.fortress_v5_drug,
                "fortress_v7_evidence": i.fortress_v7_evidence,
            }
            for i in items
        ],
    }


@router.get("/lineage/{patient_id}", response_model=PlanLineageResponse)
def get_plan_lineage(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get plan evolution history for a patient. Per-patient access (admin /
    assigned doctor / clinic_admin / audited cross-clinic) via
    ``assert_patient_access``."""
    assert_patient_access(db, current_user, patient_id, clinic_id)

    lineage = (
        db.query(PlanLineage)
        .filter(PlanLineage.patient_id == patient_id)
        .order_by(PlanLineage.sequence_number.asc())
        .all()
    )

    return {
        "patient_id": patient_id,
        "lineage": [
            {
                "sequence": l.sequence_number,
                "plan_id": str(l.plan_id),
                "reason": l.reason,
                "phase": l.phase_at_generation,
                "previous_plan_id": str(l.previous_plan_id) if l.previous_plan_id else None,
                "improvements": l.improvements_from_previous,
                "drug_changes": l.drug_changes_from_previous,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in lineage
        ],
    }


@router.post("/signoff", response_model=SignoffResponse)
def submit_signoff(
    request: SignoffRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Doctor signoff on a generated plan.

    ``request.plan_id`` may be a ledger UUID or a ``RehabPlan`` integer id —
    the server resolves it to the underlying ledger UUID before persisting
    the signoff row (``DoctorSignoff.plan_id`` is a UUID FK).
    """
    # Validate action early — the service raises ValueError for invalid
    # actions, which would surface as an opaque 500 without this guard.
    _valid_actions = {"APPROVE", "APPROVE_WITH_EDITS", "REJECT", "ACKNOWLEDGED"}
    if request.action not in _valid_actions:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid action '{request.action}'. Expected one of: {sorted(_valid_actions)}."
            ),
        )

    entry, pid = _resolve_ledger_entry(db, request.plan_id, clinic_id, current_user)

    try:
        signoff = create_signoff(
            db=db,
            plan_id=pid,
            doctor_user_id=current_user.id,
            action=request.action,
            plan_json=request.plan_json or {},
            edits_made=request.edits_made,
            edit_rationale=request.edit_rationale,
            override_rules=request.override_rules,
            override_justification=request.override_justification,
            drug_alerts_reviewed=request.drug_alerts_reviewed,
            drug_alert_actions=request.drug_alert_actions,
        )
        db.commit()
        # After commit, the ORM should have populated signoff.id. Refresh
        # defensively in case the session didn't auto-expire the attribute.
        if signoff.id is None:
            db.refresh(signoff)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.error(
            "signoff_persistence_failed",
            extra={
                "plan_id": str(pid),
                "doctor_user_id": current_user.id,
                "action": request.action,
                "error_type": type(exc).__name__,
                "error": str(exc)[:500],
            },
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail="Failed to persist doctor signoff. See server logs for details.",
        )

    return {
        "signoff_id": signoff.id,
        "action": signoff.action,
        "plan_id": str(pid),
    }


@router.get("/pending-reviews", response_model=PendingReviewsResponse)
def pending_reviews(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get plans pending this doctor's review. Clinic-scoped."""
    all_pending: List[Dict[str, Any]] = get_pending_reviews(db, current_user.id)

    if not all_pending:
        return {"pending": []}

    # Restrict to patients in the active clinic. Doctors may be assigned to
    # multiple clinics — only surface reviews for the clinic they chose.
    patient_ids = {row["patient_id"] for row in all_pending if row.get("patient_id")}
    if not patient_ids:
        return {"pending": []}

    clinic_patient_ids = {
        pid
        for (pid,) in db.query(Patient.id)
        .filter(
            Patient.id.in_(patient_ids),
            Patient.clinic_id == clinic_id,
        )
        .all()
    }

    scoped = [row for row in all_pending if row.get("patient_id") in clinic_patient_ids]
    return {"pending": scoped}
