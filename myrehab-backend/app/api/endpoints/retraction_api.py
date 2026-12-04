"""
Retraction Watchdog API - View, manage, and resolve retracted evidence.
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import Optional

from app.db.database import get_db
from app.api.deps import require_admin
from app.models.evidence_retraction_log import EvidenceRetractionLog
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.services.rehab.retraction_watchdog import RetractionWatchdog

from app.schemas.responses import (
    RetractionListResponse,
    SuspendedExercisesResponse,
    RetractionScanResponse,
    RetractionReviewResponse,
    RetractionStatsResponse,
)


router = APIRouter()


@router.get("/", response_model=RetractionListResponse)
def list_retractions(
    current_user=Depends(require_admin()),
    status: Optional[str] = Query(
        None, description="Filter: SUSPENDED, REVIEWED_SAFE, REVIEWED_REPLACED, DISMISSED"
    ),
    db: Session = Depends(get_db),
):
    """List all retraction log entries."""
    q = db.query(EvidenceRetractionLog).order_by(EvidenceRetractionLog.created_at.desc())
    if status:
        q = q.filter(EvidenceRetractionLog.status == status)
    entries = q.all()
    return {
        "total": len(entries),
        "suspended": sum(1 for e in entries if e.status == "SUSPENDED"),
        "entries": [e.to_dict() for e in entries],
    }


@router.get("/suspended-exercises", response_model=SuspendedExercisesResponse)
def get_suspended_exercises(
    current_user=Depends(require_admin()), db: Session = Depends(get_db)
) -> dict:
    """Get all exercise IDs currently suspended due to retracted evidence."""
    ids = RetractionWatchdog.get_suspended_exercise_ids(db)
    return {
        "count": len(ids),
        "exercise_ids": sorted(ids),
    }


@router.post("/scan", response_model=RetractionScanResponse)
async def trigger_scan(
    current_user=Depends(require_admin()), db: Session = Depends(get_db)
) -> dict:
    """Manually trigger a retraction scan (admin only)."""
    watchdog = RetractionWatchdog(db)
    try:
        result = await watchdog.run_full_scan()
    except PermissionAuthorityError as exc:
        raise HTTPException(403, detail={
            "code": "SOURCE_PERMISSION_REQUIRED",
            "message": "Retraction scan requires reviewed service authority; existing suspensions remain in force.",
        }) from exc
    return {
        "message": "Retraction scan complete",
        "stats": result,
    }


@router.put("/{pmid}/review", response_model=RetractionReviewResponse)
def review_retraction(
    pmid: str,
    current_user=Depends(require_admin()),
    status: str = Query(..., description="REVIEWED_SAFE, REVIEWED_REPLACED, or DISMISSED"),
    reviewer: str = Query(..., description="Name of clinical reviewer"),
    notes: str = Query("", description="Review notes"),
    replacement: str = Query("", description="Replacement PMID or guideline"),
    db: Session = Depends(get_db),
):
    """Clinical reviewer resolves a retracted evidence entry."""
    valid_statuses = {"REVIEWED_SAFE", "REVIEWED_REPLACED", "DISMISSED"}
    if status not in valid_statuses:
        raise HTTPException(400, f"Status must be one of: {valid_statuses}")

    entry = RetractionWatchdog.review_retraction(db, pmid, reviewer, status, notes, replacement)
    if not entry:
        raise HTTPException(404, f"PMID {pmid} not found in retraction log")
    return {
        "status": status,
        "pmid": pmid,
        "message": f"PMID {pmid} marked as {status}",
        "entry": entry.to_dict(),
    }


@router.get("/stats", response_model=RetractionStatsResponse)
def retraction_stats(current_user=Depends(require_admin()), db: Session = Depends(get_db)) -> dict:
    """Summary statistics for the retraction watchdog."""
    from sqlalchemy import func

    total = db.query(func.count(EvidenceRetractionLog.id)).scalar() or 0
    suspended = (
        db.query(func.count(EvidenceRetractionLog.id))
        .filter(EvidenceRetractionLog.status == "SUSPENDED")
        .scalar()
        or 0
    )
    reviewed = total - suspended
    total_items = db.query(func.sum(EvidenceRetractionLog.total_impacted_items)).scalar() or 0

    return {
        "total_retractions": total,
        "suspended": suspended,
        "reviewed": reviewed,
        "total_impacted_items": total_items,
        "last_scan": db.query(func.max(EvidenceRetractionLog.created_at)).scalar(),
    }
