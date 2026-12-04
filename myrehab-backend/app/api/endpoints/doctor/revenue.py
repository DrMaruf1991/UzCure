from typing import Dict, List

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.api.deps.tenant import get_current_clinic_id
from app.core.clinic_time import clinic_date_of, clinic_today
from app.db.database import get_db
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.schemas.responses import DoctorRevenueOverviewResponse
from app.services.doctor_rewards_service import doctor_eligible_reward_amounts

from .common import (
    _ACTIVE_PLAN_STATUSES,
    _COMPLETED_TASK_STATUS,
    _add_months,
    _month_key,
)

router = APIRouter()


@router.get("/revenue-overview", response_model=DoctorRevenueOverviewResponse)
def get_doctor_revenue_overview(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    months: int = Query(default=6, ge=1, le=24),
):
    doctor_user_id = get_user_id_as_int(current_user)

    # DoctorPatient.clinic_id is the canonical "doctor serves patient at this
    # clinic" link — per invariant a patient is auto-enrolled into the clinic
    # where the relationship is created, so Patient.clinic_id matches. We
    # filter on DoctorPatient.clinic_id only to stay resilient if that
    # invariant drifts.
    assigned = (
        db.query(DoctorPatient.patient_id)
        .join(Patient, Patient.id == DoctorPatient.patient_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
            Patient.enrollment_status == "active",
        )
        .all()
    )
    patient_ids = [row.patient_id for row in assigned]

    # Clinic calendar months (Asia/Tashkent), like every clinic-facing day boundary.
    current_month_start = clinic_today().replace(day=1)
    month_starts = [_add_months(current_month_start, -idx) for idx in range(months - 1, -1, -1)]
    month_keys = [_month_key(month_start) for month_start in month_starts]
    next_month_start = _add_months(current_month_start, 1)

    if not patient_ids:
        empty_trend = [
            {
                "month": key,
                "label": month_start.strftime("%b"),
                "revenue_uzs": 0.0,
                "completed_tasks": 0,
                "approved_plans": 0,
            }
            for key, month_start in zip(month_keys, month_starts)
        ]
        return {
            "metrics": {
                "total_revenue_uzs": 0.0,
                "monthly_recurring_revenue_uzs": 0.0,
                "patients_count": 0,
                "growth_percent": 0.0,
            },
            "wallet": {"balance_uzs": 0.0, "monthly_change_uzs": 0.0},
            "trend": empty_trend,
        }

    latest_plan_rows = (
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
    for row in latest_plan_rows:
        if row.patient_id in latest_plan_by_patient:
            continue
        latest_plan_by_patient[row.patient_id] = row

    active_patient_ids = {
        patient_id
        for patient_id, plan in latest_plan_by_patient.items()
        if (plan.status or "").lower() in _ACTIVE_PLAN_STATUSES
    }

    completed_task_rows = (
        db.query(DailyTask.scheduled_date)
        .filter(
            DailyTask.patient_id.in_(patient_ids),
            DailyTask.status == _COMPLETED_TASK_STATUS,
            DailyTask.scheduled_date >= month_starts[0],
            DailyTask.scheduled_date < next_month_start,
        )
        .all()
    )
    completed_tasks_by_month: Dict[str, int] = {key: 0 for key in month_keys}
    for row in completed_task_rows:
        task_date = row.scheduled_date
        key = _month_key(task_date)
        if key in completed_tasks_by_month:
            completed_tasks_by_month[key] += 1

    approved_plan_rows = (
        db.query(RehabPlan.approved_at)
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version.is_(True),
            RehabPlan.approved_at.is_not(None),
        )
        .all()
    )
    approved_plans_by_month: Dict[str, int] = {key: 0 for key in month_keys}
    for row in approved_plan_rows:
        approved_at = row.approved_at
        if not approved_at:
            continue
        approved_date = clinic_date_of(approved_at)
        key = _month_key(approved_date)
        if key in approved_plans_by_month:
            approved_plans_by_month[key] += 1

    # Revenue is read from the backend-authoritative doctor reward ledger
    # (DoctorRewardLedger) using the SAME eligibility rule as /doctor/rewards/audit
    # — so this dashboard and the rewards audit never disagree. Each eligible
    # reward is attributed to the calendar month of its subscription period.
    # Rows are written by the subscription reward pipeline; when none exist the
    # totals are simply 0 (data-driven, not hardcoded).
    collected_revenue_by_month: Dict[str, float] = {key: 0.0 for key in month_keys}
    wanted_months = set(month_keys)
    for period_start, reward_amount in doctor_eligible_reward_amounts(
        db, doctor_user_id=doctor_user_id, clinic_id=clinic_id
    ):
        if period_start is None:
            continue
        period_date = clinic_date_of(period_start)
        key = _month_key(period_date)
        if key in wanted_months:
            collected_revenue_by_month[key] = round(
                collected_revenue_by_month[key] + float(reward_amount), 2
            )
    # MRR proxy: the current calendar month's eligible reward revenue.
    monthly_recurring_revenue_uzs = float(
        collected_revenue_by_month.get(_month_key(current_month_start), 0.0)
    )

    trend: List[dict] = []
    for key, month_start in zip(month_keys, month_starts):
        completed_tasks = int(completed_tasks_by_month.get(key, 0))
        approved_plans = int(approved_plans_by_month.get(key, 0))
        month_revenue = float(round(collected_revenue_by_month.get(key, 0.0), 2))

        trend.append(
            {
                "month": key,
                "label": month_start.strftime("%b"),
                "revenue_uzs": float(round(month_revenue, 2)),
                "completed_tasks": completed_tasks,
                "approved_plans": approved_plans,
            }
        )

    total_revenue_uzs = float(round(sum(item["revenue_uzs"] for item in trend), 2))
    current_month_revenue = float(trend[-1]["revenue_uzs"]) if trend else 0.0
    previous_month_revenue = float(trend[-2]["revenue_uzs"]) if len(trend) > 1 else 0.0
    monthly_change_uzs = float(round(current_month_revenue - previous_month_revenue, 2))
    if previous_month_revenue > 0:
        growth_percent = round((monthly_change_uzs / previous_month_revenue) * 100.0, 1)
    else:
        growth_percent = 100.0 if current_month_revenue > 0 else 0.0

    return {
        "metrics": {
            "total_revenue_uzs": total_revenue_uzs,
            "monthly_recurring_revenue_uzs": monthly_recurring_revenue_uzs,
            "patients_count": int(len(active_patient_ids)),
            "growth_percent": float(growth_percent),
        },
        "wallet": {
            "balance_uzs": total_revenue_uzs,
            "monthly_change_uzs": monthly_change_uzs,
        },
        "trend": trend,
    }


@router.get("/revenue-overview/export.csv")
def export_revenue_overview_csv(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    months: int = Query(default=6, ge=1, le=24),
):
    """CSV export of the doctor revenue trend (same window as `/revenue-overview`)."""
    import csv
    import io
    from datetime import datetime, timezone
    from fastapi.responses import Response

    overview = get_doctor_revenue_overview(
        current_user=current_user,
        db=db,
        clinic_id=clinic_id,
        months=months,
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["month", "label", "revenue_uzs", "completed_tasks", "approved_plans"])
    for row in overview.get("trend", []):
        writer.writerow(
            [
                row.get("month", ""),
                row.get("label", ""),
                row.get("revenue_uzs", 0),
                row.get("completed_tasks", 0),
                row.get("approved_plans", 0),
            ]
        )

    fname = f"revenue-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')}.csv"
    return Response(
        content=buf.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
