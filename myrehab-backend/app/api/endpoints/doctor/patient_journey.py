from app.core.clinic_time import clinic_today
from datetime import timedelta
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
from app.schemas.responses import DoctorPatientJourneyResponse

from .common import _ACTIVE_PLAN_STATUSES, _COMPLETED_TASK_STATUS, _completion_rate

router = APIRouter()


@router.get("/patient-journey", response_model=DoctorPatientJourneyResponse)
def get_doctor_patient_journey(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    doctor_user_id = get_user_id_as_int(current_user)

    assigned = (
        db.query(
            DoctorPatient.patient_id, User.encrypted_full_name.label("name"), Patient.diagnosis
        )
        .join(Patient, Patient.id == DoctorPatient.patient_id)
        .outerjoin(User, User.id == Patient.user_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
            Patient.enrollment_status == "active",
        )
        .all()
    )
    if not assigned:
        return {
            "metrics": {
                "average_completion_percent": 0.0,
                "active_patients": 0,
                "average_recovery_weeks": 0.0,
            },
            "progress": [],
            "pagination": {"page": page, "page_size": page_size, "total": 0},
        }

    patient_ids = [row.patient_id for row in assigned]
    patient_name_map: Dict[int, str] = {
        row.patient_id: row.name or f"Patient #{row.patient_id}" for row in assigned
    }
    patient_diagnosis_map: Dict[int, str | None] = {
        row.patient_id: row.diagnosis for row in assigned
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
    latest_plan_by_patient: Dict[int, RehabPlan] = {}
    for plan in plan_rows:
        if plan.patient_id in latest_plan_by_patient:
            continue
        latest_plan_by_patient[plan.patient_id] = plan

    active_patient_ids = {
        patient_id
        for patient_id, plan in latest_plan_by_patient.items()
        if (plan.status or "").lower() in _ACTIVE_PLAN_STATUSES
    }
    scoped_patient_ids = list(active_patient_ids or patient_ids)

    today = clinic_today()
    current_start = today - timedelta(days=6)
    previous_start = today - timedelta(days=13)
    previous_end = today - timedelta(days=7)

    current_rows = (
        db.query(
            DailyTask.patient_id.label("patient_id"),
            func.count(DailyTask.id).label("total"),
            func.sum(case((DailyTask.status == _COMPLETED_TASK_STATUS, 1), else_=0)).label(
                "completed"
            ),
        )
        .filter(
            DailyTask.patient_id.in_(scoped_patient_ids),
            DailyTask.scheduled_date >= current_start,
            DailyTask.scheduled_date <= today,
        )
        .group_by(DailyTask.patient_id)
        .all()
    )
    previous_rows = (
        db.query(
            DailyTask.patient_id.label("patient_id"),
            func.count(DailyTask.id).label("total"),
            func.sum(case((DailyTask.status == _COMPLETED_TASK_STATUS, 1), else_=0)).label(
                "completed"
            ),
        )
        .filter(
            DailyTask.patient_id.in_(scoped_patient_ids),
            DailyTask.scheduled_date >= previous_start,
            DailyTask.scheduled_date <= previous_end,
        )
        .group_by(DailyTask.patient_id)
        .all()
    )

    current_map: Dict[int, tuple[int, int]] = {
        row.patient_id: (int(row.total or 0), int(row.completed or 0)) for row in current_rows
    }
    previous_map: Dict[int, tuple[int, int]] = {
        row.patient_id: (int(row.total or 0), int(row.completed or 0)) for row in previous_rows
    }

    total_current_tasks = sum(total for total, _ in current_map.values())
    total_current_completed = sum(completed for _, completed in current_map.values())
    average_completion_percent = _completion_rate(total_current_tasks, total_current_completed)

    active_plan_rows = [
        latest_plan_by_patient[pid]
        for pid in scoped_patient_ids
        if latest_plan_by_patient.get(pid) is not None
    ]
    recovery_values = [
        float(plan.duration_weeks) for plan in active_plan_rows if plan.duration_weeks
    ]
    average_recovery_weeks = (
        round((sum(recovery_values) / len(recovery_values)), 1) if recovery_values else 0.0
    )

    trimmed_search = (search or "").strip().lower()
    progress_rows: List[dict] = []
    for patient_id in scoped_patient_ids:
        patient_name = patient_name_map.get(patient_id, f"Patient #{patient_id}")
        diagnosis = (
            latest_plan_by_patient[patient_id].diagnosis
            if latest_plan_by_patient.get(patient_id)
            and latest_plan_by_patient[patient_id].diagnosis
            else None
        ) or patient_diagnosis_map.get(patient_id)
        if trimmed_search:
            if (
                trimmed_search not in patient_name.lower()
                and trimmed_search not in (diagnosis or "").lower()
            ):
                continue

        current_total, current_completed = current_map.get(patient_id, (0, 0))
        previous_total, previous_completed = previous_map.get(patient_id, (0, 0))
        current_percent = _completion_rate(current_total, current_completed)
        previous_percent = _completion_rate(previous_total, previous_completed)
        trend_delta = round(current_percent - previous_percent, 1)

        latest_plan = latest_plan_by_patient.get(patient_id)
        progress_rows.append(
            {
                "patient_id": patient_id,
                "patient_name": patient_name,
                "diagnosis": diagnosis,
                "completion_percent": current_percent,
                "trend_delta_percent": trend_delta,
                "active_plan": bool(
                    latest_plan and (latest_plan.status or "").lower() in _ACTIVE_PLAN_STATUSES
                ),
                "plan_status": latest_plan.status if latest_plan else None,
            }
        )

    progress_rows.sort(key=lambda item: item["patient_name"].lower())

    total_filtered = len(progress_rows)
    offset = (page - 1) * page_size
    paged_rows = progress_rows[offset : offset + page_size]

    return {
        "metrics": {
            "average_completion_percent": float(average_completion_percent),
            "active_patients": int(len(active_patient_ids)),
            "average_recovery_weeks": float(average_recovery_weeks),
        },
        "progress": paged_rows,
        "pagination": {"page": page, "page_size": page_size, "total": total_filtered},
    }
