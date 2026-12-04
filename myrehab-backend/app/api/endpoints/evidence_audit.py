"""
Evidence Audit Endpoint -- Regulatory Defensibility
=====================================================
Full evidence pack for any AI-generated plan.
Admin/auditor-only -- never shown to patients or doctors by default.

Endpoints:
  GET /api/admin/plans/{plan_id}/evidence         -- Full evidence pack
  GET /api/admin/plans/{plan_id}/evidence/compare  -- Compare two plans
"""

import json
import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import require_admin
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.ai_audit_log import AIAuditLog

logger = logging.getLogger(__name__)
from app.schemas.responses import EvidenceAuditResponse, EvidenceCompareResponse

router = APIRouter()


@router.get("/plans/{plan_id}/evidence", response_model=EvidenceAuditResponse)
def get_plan_evidence(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """
    Full evidence pack for regulatory audit.
    Returns: every exercise source, society citation, guideline reference,
    retrieval timestamp, model version, prompt hash, hallucination score.
    """
    plan = db.query(RehabPlan).filter(RehabPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(404, "Plan not found")

    exercises = db.query(PlanExercise).filter(PlanExercise.plan_id == plan_id).all()

    # Get audit trail for this plan
    audit = (
        db.query(AIAuditLog)
        .filter(
            AIAuditLog.patient_id == plan.patient_id,
            AIAuditLog.action_type == "plan_generation",
        )
        .order_by(AIAuditLog.timestamp.desc())
        .first()
    )

    # Exercise-level evidence
    exercise_evidence = []
    for ex in exercises:
        exercise_evidence.append(
            {
                "exercise_id": ex.exercise_id,
                "exercise_name": ex.exercise_name,
                "target_area": ex.target_area,
                "evidence_level": ex.evidence_level,
                "evidence_source": ex.evidence_source,
                "safety_level": ex.safety_level,
                "body_system": ex.body_system,
                "body_region": ex.body_region,
                "sets": ex.sets,
                "reps": ex.reps,
                "hold_seconds": ex.hold_seconds,
                "video_url": ex.video_url,
                "video_evidence_level": ex.video_evidence_level,
                "applicable_conditions": ex.applicable_conditions,
                "precautions": ex.precautions,
            }
        )

    # Audit trail data
    audit_data = None
    if audit:
        sf = audit.safety_flags or {}
        audit_data = {
            "audit_id": audit.audit_id,
            "model_name": audit.model_name,
            "model_version": audit.model_version,
            "engine_version": audit.engine_version,
            "prompt_hash": sf.get("prompt_hash"),
            "input_hash": audit.input_hash,
            "output_hash": audit.output_hash,
            "hallucination_score": sf.get("hallucination_score"),
            "coverage_score": sf.get("coverage_score"),
            "safety_verdict": sf.get("safety_verdict"),
            "tokens_used": audit.tokens_used,
            "latency_seconds": audit.latency_seconds,
            "timestamp": audit.timestamp.isoformat() if audit.timestamp else None,
            "reviewed_by": audit.reviewed_by_id,
            "reviewed_at": audit.reviewed_at.isoformat()
            if hasattr(audit, "reviewed_at") and audit.reviewed_at
            else None,
            "status": audit.status,
        }

    # Raw AI evidence (guidelines, assessment tools from plan JSON)
    raw_evidence = None
    try:
        if plan.ai_raw_response:
            raw = (
                plan.ai_raw_response
                if isinstance(plan.ai_raw_response, dict)
                else json.loads(plan.ai_raw_response)
            )
            rp = raw.get("rehabilitation_plan", raw)
            raw_evidence = {
                "evidence_base": rp.get("evidence_base", {}),
                "guideline_references": rp.get("guidelines", rp.get("guideline_references", [])),
                "assessment_tools": rp.get("assessment_tools", rp.get("assessment_scales", [])),
                "societies_cited": rp.get("societies", []),
            }
    except Exception as e:
        logger.warning(f"Could not parse raw AI response for plan {plan_id}: {e}")

    return {
        "plan_id": plan_id,
        "patient_id": plan.patient_id,
        "diagnosis": plan.diagnosis,
        "engine_version": plan.engine_version,
        "safety_verdict": plan.safety_verdict,
        "created_at": plan.created_at.isoformat() if plan.created_at else None,
        "coverage_score": getattr(plan, "coverage_score", None),
        "hallucination_score": getattr(plan, "hallucination_score", None),
        "requires_review": getattr(plan, "requires_review", None),
        "exercise_count": len(exercise_evidence),
        "exercises": exercise_evidence,
        "audit_trail": audit_data,
        "raw_evidence": raw_evidence,
    }


@router.get("/plans/{plan_id}/evidence/compare", response_model=EvidenceCompareResponse)
def compare_plan_evidence(
    plan_id: int,
    compare_with: int = Query(..., description="Plan ID to compare against"),
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """Compare evidence packs between two plans (A/B testing, version comparison)."""
    plan_a = db.query(RehabPlan).filter(RehabPlan.id == plan_id).first()
    plan_b = db.query(RehabPlan).filter(RehabPlan.id == compare_with).first()
    if not plan_a or not plan_b:
        raise HTTPException(404, "One or both plans not found")

    exercises_a = db.query(PlanExercise).filter(PlanExercise.plan_id == plan_id).all()
    exercises_b = db.query(PlanExercise).filter(PlanExercise.plan_id == compare_with).all()

    ids_a = {ex.exercise_id for ex in exercises_a}
    ids_b = {ex.exercise_id for ex in exercises_b}

    return {
        "plan_a": {
            "id": plan_id,
            "diagnosis": plan_a.diagnosis,
            "exercise_count": len(exercises_a),
            "engine_version": plan_a.engine_version,
            "safety_verdict": plan_a.safety_verdict,
        },
        "plan_b": {
            "id": compare_with,
            "diagnosis": plan_b.diagnosis,
            "exercise_count": len(exercises_b),
            "engine_version": plan_b.engine_version,
            "safety_verdict": plan_b.safety_verdict,
        },
        "common_exercises": sorted(ids_a & ids_b),
        "only_in_a": sorted(ids_a - ids_b),
        "only_in_b": sorted(ids_b - ids_a),
        "overlap_pct": round(len(ids_a & ids_b) / max(len(ids_a | ids_b), 1) * 100, 1),
    }
