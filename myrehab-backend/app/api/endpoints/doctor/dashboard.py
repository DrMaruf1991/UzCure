from app.core.clinic_time import clinic_today
from threading import Lock
from time import monotonic
from typing import Dict

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.models.notification import Notification
from sqlalchemy import cast, Integer as _SAInteger
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.user import User
from app.models.rehab_plan import RehabPlan
from app.schemas.responses import DoctorDashboardSummaryResponse
from app.services import cache_service
from app.services.cache_service import DASHBOARD_STATS_TTL, dashboard_stats_key
from app.services import alert_compat as ac

from .common import (
    _ACTIVE_PLAN_STATUSES,
    _COMPLETED_TASK_STATUS,
    _PENDING_PLAN_STATUSES,
    _humanize_relative_time,
    _plan_safety_bucket,
)

router = APIRouter()
_CACHE_LOCK = Lock()
_CACHE_TTL_SECONDS = 45
_DASHBOARD_CACHE: Dict[tuple[int, int], tuple[float, dict]] = {}


def _get_cached_payload(doctor_id: int, clinic_id: int) -> dict | None:
    """
    Two-tier cache lookup: L1 in-memory (45s) → L2 Redis (2 min).

    Returns the cached payload or None on a full miss.
    HIPAA note: dashboard aggregates (counts, plan IDs) are safe to cache.
    Patient names are included in adherence_risks / safety_alerts —
    these are operational metrics visible to the doctor and not PHI in
    the strictest sense when stored server-side, but we accept the brief
    Redis TTL (2 min) as an acceptable operational trade-off for clinic
    staff. Names are never logged or exposed to unauthorised parties.
    """
    # L1: in-memory
    mem_key = (doctor_id, clinic_id)
    now = monotonic()
    with _CACHE_LOCK:
        cached = _DASHBOARD_CACHE.get(mem_key)
        if cached:
            expires_at, payload = cached
            if expires_at > now:
                return payload
            _DASHBOARD_CACHE.pop(mem_key, None)

    # L2: Redis
    redis_key = dashboard_stats_key(doctor_id, clinic_id)
    redis_payload = cache_service.get_cached(redis_key)
    if redis_payload is not None:
        # Warm L1 so subsequent requests in the same process skip Redis.
        with _CACHE_LOCK:
            _DASHBOARD_CACHE[mem_key] = (monotonic() + _CACHE_TTL_SECONDS, redis_payload)
        return redis_payload

    return None


def _set_cached_payload(doctor_id: int, clinic_id: int, payload: dict) -> None:
    """Store payload in both L1 (in-memory, 45s) and L2 (Redis, 2 min)."""
    mem_key = (doctor_id, clinic_id)
    expires_at = monotonic() + _CACHE_TTL_SECONDS
    with _CACHE_LOCK:
        # Opportunistic sweep: evict expired entries before inserting a new one
        # to prevent the dict growing unbounded (one entry per doctor, never pruned).
        now = monotonic()
        stale = [k for k, (exp, _) in _DASHBOARD_CACHE.items() if exp <= now]
        for k in stale:
            _DASHBOARD_CACHE.pop(k, None)
        _DASHBOARD_CACHE[mem_key] = (expires_at, payload)

    # L2: Redis — longer TTL allows cross-process / cross-restart hits.
    redis_key = dashboard_stats_key(doctor_id, clinic_id)
    cache_service.set_cached(redis_key, payload, DASHBOARD_STATS_TTL)


@router.get(
    "/dashboard",
    response_model=DoctorDashboardSummaryResponse,
    summary="Get doctor dashboard summary",
    description="Returns the doctor's dashboard with key metrics (patient count, active plans, "
    "pending approvals, alerts), adherence risk patients, safety alerts, "
    "recent plans, and safety summary. Cached for 45 seconds unless refresh_cache=true.",
    responses={
        403: {"description": "Not a verified doctor"},
    },
)
def get_doctor_dashboard_summary(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    refresh_cache: bool = Query(default=False, description="Set true to bypass 45s cache"),
):
    doctor_user_id = get_user_id_as_int(current_user)
    doctor_name = current_user.full_name or "Doctor"

    if not refresh_cache:
        cached_payload = _get_cached_payload(doctor_user_id, clinic_id)
        if cached_payload is not None:
            return cached_payload
    else:
        # Hard refresh: evict both L1 and L2 so fresh data is fetched below.
        with _CACHE_LOCK:
            _DASHBOARD_CACHE.pop((doctor_user_id, clinic_id), None)
        cache_service.invalidate(dashboard_stats_key(doctor_user_id, clinic_id))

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
    patient_name_map = {
        row.patient_id: row.name or f"Patient #{row.patient_id}" for row in assigned
    }

    if not patient_ids:
        payload = {
            "doctor_name": doctor_name,
            "metrics": {
                "my_patients": 0,
                "active_plans": 0,
                "pending_approvals": 0,
                "unresolved_alerts": 0,
                "drug_alerts": 0,
                "completed_sessions_today": 0,
            },
            "adherence_risks": [],
            "safety_alerts": [],
            "recent_plans": [],
            "safety_summary": {"safe": 0, "restricted": 0, "blocked": 0, "pending": 0},
        }
        _set_cached_payload(doctor_user_id, clinic_id, payload)
        return payload

    today = clinic_today()

    active_plans = (
        db.query(func.count(func.distinct(RehabPlan.patient_id)))
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version.is_(True),
            func.lower(RehabPlan.status).in_(list(_ACTIVE_PLAN_STATUSES)),
        )
        .scalar()
        or 0
    )

    pending_approvals = (
        db.query(func.count(RehabPlan.id))
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version.is_(True),
            RehabPlan.is_approved.is_(False),
            func.lower(RehabPlan.status).in_(list(_PENDING_PLAN_STATUSES)),
        )
        .scalar()
        or 0
    )

    # Notification rows replaced legacy Alert; patient_id lives in
    # template_params JSONB so we cast the .astext value for the IN filter.
    _notif_patient_id = cast(Notification.template_params["patient_id"].astext, _SAInteger)
    # Rows imported by v979/v980 are excluded from the dashboard counters — the
    # worklist tile must reflect live clinical workload, not ported history. The
    # marker the backfill wrote is what identifies them; reference_type is not,
    # because live alerts carry the same value and were being dropped with them.
    _live = ac.not_migration_backfill()
    unresolved_alerts = (
        db.query(func.count(Notification.id))
        .filter(
            _notif_patient_id.in_(patient_ids),
            Notification.is_resolved.is_(False),
            _live,
        )
        .scalar()
        or 0
    )

    drug_alerts = (
        db.query(func.count(Notification.id))
        .filter(
            _notif_patient_id.in_(patient_ids),
            Notification.is_resolved.is_(False),
            _live,
            func.lower(Notification.notification_type).in_(
                ["medication_interaction", "drug", "interaction", "ddi", "drug_interaction"]
            ),
        )
        .scalar()
        or 0
    )

    completed_sessions_today = (
        db.query(func.count(DailyTask.id))
        .filter(
            DailyTask.patient_id.in_(patient_ids),
            DailyTask.scheduled_date == today,
            DailyTask.status == _COMPLETED_TASK_STATUS,
        )
        .scalar()
        or 0
    )

    # Raw adherence remains available in patient/plan views, but it is not a
    # clinical risk without a clinician-approved patient-specific threshold.
    adherence_risks = []

    safety_alert_rows = (
        db.query(Notification)
        .filter(
            _notif_patient_id.in_(patient_ids),
            Notification.is_resolved.is_(False),
            _live,
        )
        .order_by(Notification.created_at.desc())
        .limit(5)
        .all()
    )

    def _row_patient_id(row: Notification) -> int:
        try:
            return int((row.template_params or {}).get("patient_id"))
        except (TypeError, ValueError):
            return 0

    # Notification.priority replaced legacy Alert.severity. Map to the same
    # 4-value vocabulary the dashboard contract has shipped with.
    _priority_to_severity = {
        "critical": "critical",
        "high": "high",
        "normal": "medium",
    }
    safety_alerts = [
        {
            "alert_id": row.id,
            "patient_id": _row_patient_id(row),
            "patient_name": patient_name_map.get(
                _row_patient_id(row),
                f"Patient #{_row_patient_id(row)}",
            ),
            "alert": row.body or row.title or "Safety alert triggered",
            "severity": _priority_to_severity.get((row.priority or "normal").lower(), "medium"),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "time_label": _humanize_relative_time(row.created_at),
        }
        for row in safety_alert_rows
    ]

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

    safety_summary = {"safe": 0, "restricted": 0, "blocked": 0, "pending": 0}
    recent_plans = []
    seen_patients = set()
    for plan in plan_rows:
        bucket, bucket_display = _plan_safety_bucket(plan)
        safety_summary[bucket] += 1
        if plan.patient_id in seen_patients:
            continue
        seen_patients.add(plan.patient_id)
        recent_plans.append(
            {
                "plan_id": plan.id,
                "patient_id": plan.patient_id,
                "patient_name": patient_name_map.get(
                    plan.patient_id, f"Patient #{plan.patient_id}"
                ),
                "diagnosis": plan.diagnosis,
                "status": plan.status,
                "safety_bucket": bucket,
                "safety_status": bucket_display,
                "created_at": plan.created_at.isoformat() if plan.created_at else None,
            }
        )
        if len(recent_plans) >= 5:
            break

    payload = {
        "doctor_name": doctor_name,
        "metrics": {
            "my_patients": len(patient_ids),
            "active_plans": int(active_plans),
            "pending_approvals": int(pending_approvals),
            "unresolved_alerts": int(unresolved_alerts),
            "drug_alerts": int(drug_alerts),
            "completed_sessions_today": int(completed_sessions_today),
        },
        "adherence_risks": adherence_risks,
        "safety_alerts": safety_alerts,
        "recent_plans": recent_plans,
        "safety_summary": safety_summary,
    }
    _set_cached_payload(doctor_user_id, clinic_id, payload)
    return payload
