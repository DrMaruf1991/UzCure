from typing import Dict, List

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.user import User
from app.models.rehab_plan import RehabPlan
from app.schemas.responses import DoctorSafetyResultsResponse

from .common import (
    _COMPLETED_TASK_STATUS,
    _plan_safety_bucket,
)

router = APIRouter()


@router.get("/safety-results", response_model=DoctorSafetyResultsResponse)
def get_doctor_safety_results(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    search: str | None = Query(default=None, max_length=120),
    safety_bucket: str | None = Query(default=None, pattern="^(safe|restricted|blocked|pending)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    doctor_user_id = get_user_id_as_int(current_user)

    assigned = (
        db.query(DoctorPatient.patient_id, User.encrypted_full_name.label("name"))
        .join(Patient, Patient.id == DoctorPatient.patient_id)
        .outerjoin(User, User.id == Patient.user_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
            Patient.enrollment_status == "active",
        )
        .all()
    )
    patient_ids = [row.patient_id for row in assigned]
    patient_name_map: Dict[int, str] = {
        row.patient_id: row.name or f"Patient #{row.patient_id}" for row in assigned
    }

    if not patient_ids:
        return {
            "metrics": {"safe": 0, "restricted": 0, "blocked": 0, "pending": 0, "total": 0},
            "journal": [],
            "pagination": {"page": page, "page_size": page_size, "total": 0},
        }

    plan_rows = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version.is_(True),
        )
        .order_by(RehabPlan.created_at.desc())
        .all()
    )

    # Pre-compute adherence_percent per plan from daily_tasks (single grouped query)
    plan_ids = [p.id for p in plan_rows]
    adherence_map: Dict[int, float] = {}
    if plan_ids:
        task_stats = (
            db.query(
                DailyTask.plan_id,
                func.count(DailyTask.id).label("total"),
                func.sum(case((DailyTask.status == _COMPLETED_TASK_STATUS, 1), else_=0)).label(
                    "completed"
                ),
            )
            .filter(DailyTask.plan_id.in_(plan_ids))
            .group_by(DailyTask.plan_id)
            .all()
        )
        for row in task_stats:
            total = int(row.total or 0)
            if total > 0:
                completed = int(row.completed or 0)
                adherence_map[row.plan_id] = round(completed / total * 100, 1)

    metrics = {"safe": 0, "restricted": 0, "blocked": 0, "pending": 0}
    filtered_journal: List[dict] = []
    trimmed_search = (search or "").strip().lower()

    # Adherence aggregates computed across full doctor scope (not paginated slice)
    adherence_values: List[float] = []

    for plan in plan_rows:
        bucket, _ = _plan_safety_bucket(plan)
        metrics[bucket] += 1

        plan_adherence = adherence_map.get(plan.id)
        if plan_adherence is not None:
            adherence_values.append(plan_adherence)

        if safety_bucket and bucket != safety_bucket:
            continue

        patient_name = patient_name_map.get(plan.patient_id, f"Patient #{plan.patient_id}")
        diagnosis = plan.diagnosis or ""
        if (
            trimmed_search
            and trimmed_search not in patient_name.lower()
            and trimmed_search not in diagnosis.lower()
        ):
            continue

        reviewed_at = plan.validated_at or plan.approved_at or plan.updated_at or plan.created_at
        filtered_journal.append(
            {
                "plan_id": plan.id,
                "patient_id": plan.patient_id,
                "patient_name": patient_name,
                "diagnosis": plan.diagnosis,
                "plan_status": plan.status,
                "safety_bucket": bucket,
                "safety_verdict": plan.safety_verdict,
                "risk_level": plan.risk_level,
                "adherence_percent": plan_adherence,
                "reviewed_at": reviewed_at.isoformat() if reviewed_at else None,
                "created_at": plan.created_at.isoformat() if plan.created_at else None,
            }
        )

    total_filtered = len(filtered_journal)
    offset = (page - 1) * page_size
    paged_journal = filtered_journal[offset : offset + page_size]
    total_count = metrics["safe"] + metrics["restricted"] + metrics["blocked"] + metrics["pending"]

    tracked_count = len(adherence_values)
    if tracked_count > 0:
        avg_adherence_percent = round(sum(adherence_values) / tracked_count, 1)
    else:
        avg_adherence_percent = None

    return {
        "metrics": {
            "safe": int(metrics["safe"]),
            "restricted": int(metrics["restricted"]),
            "blocked": int(metrics["blocked"]),
            "pending": int(metrics["pending"]),
            "total": int(total_count),
            "avg_adherence_percent": avg_adherence_percent,
            "tracked_count": tracked_count,
            "low_adherence_count": None,
            "mid_adherence_count": None,
            "high_adherence_count": None,
            "unclassified_adherence_count": tracked_count,
        },
        "journal": paged_journal,
        "pagination": {"page": page, "page_size": page_size, "total": total_filtered},
    }
