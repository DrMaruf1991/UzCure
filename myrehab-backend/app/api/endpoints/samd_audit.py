"""
SaMD Audit API — FDA inspection-ready endpoints.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import require_role
from app.services.samd_audit import SaMDAuditTrail

from app.schemas.responses import (
    SamdAuditTrailResponse,
    SamdPendingReviewsResponse,
    SamdMetricsResponse,
    SamdReviewResponse,
)

router = APIRouter()


@router.get("/patient/{patient_id}", response_model=SamdAuditTrailResponse)
def get_patient_audit_trail(
    patient_id: int,
    limit: int = Query(default=50, le=200),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Get complete AI audit trail for a patient."""
    trail = SaMDAuditTrail(db)
    return {"patient_id": patient_id, "trail": trail.get_patient_trail(patient_id, limit)}


@router.get("/pending-reviews", response_model=SamdPendingReviewsResponse)
def get_pending_reviews(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Get all AI plans pending doctor review."""
    trail = SaMDAuditTrail(db)
    return {"pending": trail.get_pending_reviews()}


@router.get("/metrics", response_model=SamdMetricsResponse)
def get_audit_metrics(
    days: int = Query(default=30, le=365),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """System-level audit metrics for compliance reporting."""
    trail = SaMDAuditTrail(db)
    return {"metrics": trail.get_system_metrics(days)}


@router.post("/review/{audit_id}", response_model=SamdReviewResponse)
def submit_doctor_review(
    audit_id: str,
    approved: bool = True,
    notes: str = None,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Submit doctor review for AI-generated plan."""
    trail = SaMDAuditTrail(db)
    trail.log_doctor_review(audit_id, current_user.id, approved, notes=notes)
    # SamdReviewResponse requires `status`; keep reviewed/approved as extras.
    return {"status": "reviewed", "audit_id": audit_id, "reviewed": True, "approved": approved}
