from datetime import timezone

from app.core.clinic_time import CLINIC_TZ, clinic_today
from typing import Dict, List

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.models.rehab_plan import RehabPlan
from app.schemas.responses import DoctorApprovalsResponse

from .common import (
    _APPROVAL_PENDING_STATUSES,
    _humanize_relative_time,
    _parse_confidence_percent,
    _plan_safety_bucket,
)

router = APIRouter()


@router.get("/approvals", response_model=DoctorApprovalsResponse)
def get_doctor_approvals(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    search: str | None = Query(default=None, max_length=120),
    safety_bucket: str | None = Query(default=None, pattern="^(safe|restricted|blocked|pending)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    doctor_user_id = get_user_id_as_int(current_user)

    # D-13: shared assignment lookup (strict variant).
    from app.services.doctor_patient_service import get_assigned_patient_name_map

    patient_name_map: Dict[int, str] = get_assigned_patient_name_map(
        db, doctor_id=doctor_user_id, clinic_id=clinic_id
    )
    patient_ids = list(patient_name_map.keys())
    if not patient_ids:
        return {
            "metrics": {"pending_approvals": 0, "approved_today": 0, "reviewed_total": 0},
            "approvals": [],
            "pagination": {"page": page, "page_size": page_size, "total": 0},
        }

    all_plan_rows = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version.is_(True),
        )
        .order_by(RehabPlan.created_at.desc())
        .all()
    )

    today = clinic_today()
    pending_approvals = 0
    approved_today = 0
    reviewed_total = 0

    queue_items: List[dict] = []
    trimmed_search = (search or "").strip().lower()
    fallback_confidence = {"safe": 95.0, "restricted": 87.5, "pending": 91.4, "blocked": 75.0}

    for plan in all_plan_rows:
        status_lower = (plan.status or "").lower()
        is_pending = not bool(plan.is_approved) and status_lower in _APPROVAL_PENDING_STATUSES
        if is_pending:
            pending_approvals += 1

        if plan.approved_by_id == doctor_user_id and plan.approved_at:
            reviewed_total += 1
            approved_at = plan.approved_at
            # approved_at is stored UTC (DateTime(timezone=True)); compare the
            # approval's CLINIC-local calendar date to clinic "today" so
            # "approved today" is counted by the clinic's day, not the server's.
            if approved_at is not None:
                if approved_at.tzinfo is None:
                    approved_at = approved_at.replace(tzinfo=timezone.utc)
                approved_day = approved_at.astimezone(CLINIC_TZ).date()
            else:
                approved_day = None
            if approved_day == today:
                approved_today += 1
        elif status_lower == "rejected" and isinstance(plan.clinical_interpretation, dict):
            rejected_by = plan.clinical_interpretation.get("rejected_by")
            if str(rejected_by) == str(doctor_user_id):
                reviewed_total += 1

        if not is_pending:
            continue

        patient_name = patient_name_map.get(plan.patient_id, f"Patient #{plan.patient_id}")
        diagnosis = plan.diagnosis or ""
        if (
            trimmed_search
            and trimmed_search not in patient_name.lower()
            and trimmed_search not in diagnosis.lower()
        ):
            continue

        bucket, bucket_display = _plan_safety_bucket(plan)
        if safety_bucket and bucket != safety_bucket:
            continue

        confidence_percent = _parse_confidence_percent(plan.ai_confidence_level)
        if confidence_percent is None:
            confidence_percent = fallback_confidence.get(bucket, 85.0)

        queue_items.append(
            {
                "plan_id": plan.id,
                "patient_id": plan.patient_id,
                "patient_name": patient_name,
                "diagnosis": plan.diagnosis,
                "ai_model": plan.ai_provider or plan.engine_version or "Unknown model",
                "safety_bucket": bucket,
                "safety_status": bucket_display,
                "confidence_percent": float(confidence_percent),
                "submitted_at": plan.created_at.isoformat() if plan.created_at else None,
                "submitted_label": _humanize_relative_time(plan.created_at),
            }
        )

    total_filtered = len(queue_items)
    offset = (page - 1) * page_size
    paged_queue_items = queue_items[offset : offset + page_size]

    return {
        "metrics": {
            "pending_approvals": int(pending_approvals),
            "approved_today": int(approved_today),
            "reviewed_total": int(reviewed_total),
        },
        "approvals": paged_queue_items,
        "pagination": {"page": page, "page_size": page_size, "total": total_filtered},
    }
