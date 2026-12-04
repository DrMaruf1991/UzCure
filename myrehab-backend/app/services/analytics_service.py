"""
Analytics Service
=================
Generate analytics for doctors, admins, and MoH dashboards.
Created: v0.5.3
P0-4 FIX: Replaced all hardcoded mock data with real DB queries.
"""

from typing import Dict, List, Any, Optional
from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session
from sqlalchemy import case, func

from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.daily_log import DailyLog
from app.models.rehab_progress import RehabProgress
from app.models.user import User


def _is_task_completed(task: Any) -> bool:
    """Support both legacy boolean and current status-based completion fields."""
    completed_flag = getattr(task, "is_completed", None)
    if completed_flag is not None:
        return bool(completed_flag)
    return getattr(task, "status", None) == "completed"


def get_doctor_dashboard_stats(db: Session, doctor_id: int) -> Dict[str, Any]:
    """Get real dashboard statistics for a doctor."""
    # Patients assigned to this doctor
    patient_ids = [
        r.patient_id
        for r in db.query(DoctorPatient.patient_id)
        .filter(active_assignment_filter(doctor_id=doctor_id))
        .all()
    ]
    total_patients = len(patient_ids)

    if not patient_ids:
        return {
            "total_patients": 0,
            "active_patients": 0,
            "patients_this_week": 0,
            "plans_created": 0,
            "plans_this_month": 0,
            "avg_compliance_rate": 0.0,
            "patients_at_risk": 0,
            "pending_reviews": 0,
        }

    # Active patients (have active plan)
    active_patients = (
        db.query(func.count(func.distinct(RehabPlan.patient_id)))
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.status == "active",
        )
        .scalar()
        or 0
    )

    # Plans created this month
    month_start = datetime.now(timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    plans_this_month = (
        db.query(func.count(RehabPlan.id))
        .filter(
            RehabPlan.doctor_id == doctor_id,
            RehabPlan.created_at >= month_start,
        )
        .scalar()
        or 0
    )

    total_plans = (
        db.query(func.count(RehabPlan.id))
        .filter(
            RehabPlan.doctor_id == doctor_id,
        )
        .scalar()
        or 0
    )

    # Weekly compliance from tasks
    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    week_tasks = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id.in_(patient_ids),
            DailyTask.scheduled_date >= week_ago.date(),
        )
        .all()
    )
    total_tasks = len(week_tasks)
    completed_tasks = sum(1 for t in week_tasks if _is_task_completed(t))
    avg_compliance = round((completed_tasks / total_tasks * 100), 1) if total_tasks > 0 else 0.0

    # At-risk patients (compliance < 50% this week)
    tasks_by_patient = {}
    for t in week_tasks:
        tasks_by_patient.setdefault(t.patient_id, []).append(t)
    at_risk = 0
    for pid in patient_ids:
        pt_tasks = tasks_by_patient.get(pid, [])
        pt_total = len(pt_tasks)
        pt_done = sum(1 for t in pt_tasks if _is_task_completed(t))
        if pt_total > 0 and (pt_done / pt_total) < 0.5:
            at_risk += 1

    # Pending reviews
    pending_reviews = (
        db.query(func.count(RehabPlan.id))
        .filter(
            RehabPlan.doctor_id == doctor_id,
            RehabPlan.status.in_(["draft", "draft_auto", "validated"]),
        )
        .scalar()
        or 0
    )

    return {
        "total_patients": total_patients,
        "active_patients": active_patients,
        "patients_this_week": len(tasks_by_patient),
        "plans_created": total_plans,
        "plans_this_month": plans_this_month,
        "avg_compliance_rate": avg_compliance,
        "patients_at_risk": at_risk,
        "pending_reviews": pending_reviews,
    }


def get_patient_progress_summary(db: Session, patient_id: int) -> Dict[str, Any]:
    """Get real progress summary for a patient."""
    progress = db.query(RehabProgress).filter(RehabProgress.patient_id == patient_id).first()

    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.status.in_(["active", "approved", "delivered"]),
        )
        .order_by(RehabPlan.created_at.desc())
        .first()
    )

    # Compliance from tasks (last 30 days) using SQL aggregate
    month_ago = datetime.now(timezone.utc) - timedelta(days=30)
    compliance_row = (
        db.query(
            func.count(DailyTask.id).label("total"),
            func.coalesce(
                func.sum(
                    case(
                        (DailyTask.status == "completed", 1),
                        else_=0,
                    )
                ),
                0,
            ).label("completed"),
        )
        .filter(
            DailyTask.patient_id == patient_id,
            DailyTask.scheduled_date >= month_ago.date(),
        )
        .first()
    )
    total_tasks = int(getattr(compliance_row, "total", 0) or 0)
    completed_tasks = int(getattr(compliance_row, "completed", 0) or 0)
    compliance = round((completed_tasks / total_tasks * 100), 1) if total_tasks > 0 else 0.0

    # Streak calculation (windowed tasks for recent completion continuity)
    tasks = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id == patient_id,
            DailyTask.scheduled_date >= month_ago.date(),
        )
        .all()
    )
    if not isinstance(tasks, list):
        try:
            tasks = list(tasks)
        except TypeError:
            tasks = []

    today = datetime.now(timezone.utc).date()
    streak = 0
    for i in range(60):
        day = today - timedelta(days=i)
        day_tasks = [t for t in tasks if getattr(t, "scheduled_date", None) == day]
        if not day_tasks:
            continue
        if all(_is_task_completed(t) for t in day_tasks):
            streak += 1
        else:
            break

    # Pain from recent logs
    recent_logs = (
        db.query(DailyLog)
        .filter(
            DailyLog.patient_id == patient_id,
        )
        .order_by(DailyLog.created_at.desc())
        .limit(30)
        .all()
    )

    pain_current = (
        recent_logs[0].pain_level
        if recent_logs
        and hasattr(recent_logs[0], "pain_level")
        and recent_logs[0].pain_level is not None
        else None
    )
    pain_start = (
        recent_logs[-1].pain_level
        if recent_logs
        and len(recent_logs) > 1
        and hasattr(recent_logs[-1], "pain_level")
        and recent_logs[-1].pain_level is not None
        else None
    )

    return {
        "current_phase": progress.current_phase
        if progress and hasattr(progress, "current_phase")
        else 1,
        "total_phases": plan.total_phases if plan else 1,
        "days_in_plan": progress.current_day if progress else 0,
        "compliance_rate": compliance,
        "current_streak": streak,
        "exercises_completed": completed_tasks,
        "exercises_total": total_tasks,
        "pain_current": pain_current,
        "pain_start": pain_start,
        "estimated_completion": None,
    }


def get_population_health_stats(db: Session, filters: Optional[Dict] = None) -> Dict[str, Any]:
    """Get real population-level health statistics."""
    total_patients = db.query(func.count(Patient.id)).scalar() or 0
    total_doctors = db.query(func.count(User.id)).filter(User.role == "doctor").scalar() or 0
    total_plans = db.query(func.count(RehabPlan.id)).scalar() or 0

    active_patients = (
        db.query(func.count(func.distinct(RehabPlan.patient_id)))
        .filter(
            RehabPlan.status == "active",
        )
        .scalar()
        or 0
    )

    # Diagnosis distribution
    diag_rows = (
        db.query(
            RehabPlan.diagnosis_hash,
            func.min(RehabPlan.id),
            func.count(RehabPlan.id),
        )
        .filter(
            RehabPlan.diagnosis.isnot(None),
        )
        .group_by(RehabPlan.diagnosis_hash)
        .order_by(func.count(RehabPlan.id).desc())
        .limit(10)
        .all()
    )

    representative_ids = [representative_id for _h, representative_id, _c in diag_rows]
    label_rows = (
        db.query(RehabPlan.id, RehabPlan.diagnosis)
        .filter(RehabPlan.id.in_(representative_ids))
        .all()
        if representative_ids
        else []
    )
    labels = dict(label_rows)
    by_diagnosis = [
        {"diagnosis": labels.get(representative_id, "Unknown"), "count": count}
        for _hash, representative_id, count in diag_rows
    ]

    return {
        "total_patients": total_patients,
        "active_patients": active_patients,
        "total_doctors": total_doctors,
        "total_plans_created": total_plans,
        "by_diagnosis": by_diagnosis,
    }


def get_outcome_comparison(
    db: Session, diagnosis: str, patient_id: Optional[int] = None
) -> Dict[str, Any]:
    """Compare outcomes for one exact, canonically normalized diagnosis.

    Encrypted PHI cannot safely support substring scans. Exact blind-index
    matching keeps the query indexed, tenant-policy constrained, and bounded.
    """
    from app.core.encryption import blind_index_field

    exact_hash = blind_index_field(diagnosis, context="rehab_plans.diagnosis")
    pop_plans = db.query(RehabPlan).filter(RehabPlan.diagnosis_hash == exact_hash).all()

    return {
        "diagnosis": diagnosis,
        "match_mode": "exact",
        "population_size": len(pop_plans),
        "patient_stats": None,
    }


def get_risk_patients(db: Session, doctor_id: int) -> List[Dict[str, Any]]:
    """Identify patients at risk of poor outcomes (real data)."""
    patient_ids = [
        r.patient_id
        for r in db.query(DoctorPatient.patient_id)
        .filter(active_assignment_filter(doctor_id=doctor_id))
        .all()
    ]
    if not patient_ids:
        return []

    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    risk_list = []

    for pid in patient_ids:
        tasks = (
            db.query(DailyTask)
            .filter(
                DailyTask.patient_id == pid,
                DailyTask.scheduled_date >= week_ago.date(),
            )
            .all()
        )
        total = len(tasks)
        completed = sum(1 for t in tasks if _is_task_completed(t))
        if total == 0:
            continue
        compliance = completed / total

        risk_factors = []
        if compliance < 0.3:
            risk_factors.append(f"Very low compliance ({round(compliance * 100)}%)")
        elif compliance < 0.5:
            risk_factors.append(f"Low compliance ({round(compliance * 100)}%)")

        # Check for no activity in last 3 days
        three_days_ago = (datetime.now(timezone.utc) - timedelta(days=3)).date()
        recent_completed = sum(
            1
            for t in tasks
            if _is_task_completed(t) and getattr(t, "scheduled_date", None) >= three_days_ago
        )
        if recent_completed == 0:
            risk_factors.append("No activity in last 3 days")

        if risk_factors:
            patient = db.query(Patient).filter(Patient.id == pid).first()
            risk_list.append(
                {
                    "patient_id": pid,
                    "patient_name": patient.display_name if patient else f"Patient #{pid}",
                    "risk_level": "high" if compliance < 0.3 else "medium",
                    "risk_factors": risk_factors,
                    "weekly_compliance": round(compliance * 100, 1),
                }
            )

    return sorted(risk_list, key=lambda x: x.get("weekly_compliance", 100))
