from app.core.clinic_time import clinic_today
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.api.deps.tenant import get_current_clinic_id
from app.api.endpoints.doctor_patient import (
    PatientDetail,
    get_patient_or_404,
    patient_detail,
    verify_doctor_owns_patient,
)
from app.api.endpoints.doctor_workload import PatientRiskScore, _compute_risk_score
from app.api.endpoints.patient_vitals import VitalSignResponse, recent_vitals
from app.db.database import get_db
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from app.schemas.responses import DoctorPatientsRegistryResponse, PatientChart
from app.services.doctor_today import needs_attention_patient_ids
from app.services.patient_chart_service import build_patient_chart

from .common import (
    _ACTIVE_PLAN_STATUSES,
    _COMPLETED_TASK_STATUS,
    _humanize_relative_time,
    _normalize_registry_plan_status,
)

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/patients", response_model=DoctorPatientsRegistryResponse)
def get_doctor_patients_registry(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    search: str | None = Query(default=None, max_length=120),
    plan_status: str | None = Query(default=None, pattern="^(active|completed|pending)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    doctor_user_id = get_user_id_as_int(current_user)
    doctor_name = current_user.full_name or "Doctor"

    assigned_rows = (
        db.query(DoctorPatient.patient_id)
        .join(Patient, Patient.id == DoctorPatient.patient_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
            Patient.enrollment_status == "active",
        )
        .all()
    )
    # Defensive dedupe: assignment history can contain multiple active-link rows in edge cases.
    patient_ids = sorted({row.patient_id for row in assigned_rows})

    if not patient_ids:
        return {
            "metrics": {
                "total_patients": 0,
                "active_plans": 0,
                "recovery_rate": 0.0,
                "active_today": 0,
                "needs_attention_count": 0,
            },
            "patients": [],
            "pagination": {"page": page, "page_size": page_size, "total": 0},
        }

    # The mobile list's "needs attention" group: computed once for the whole
    # caseload and uncapped, so a flag never depends on which page is open.
    attention_ids = needs_attention_patient_ids(
        db, doctor_user_id=doctor_user_id, clinic_id=clinic_id, patient_ids=patient_ids
    )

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

    progress_window_start = clinic_today() - timedelta(days=13)
    progress_rows = (
        db.query(
            DailyTask.patient_id.label("patient_id"),
            func.count(DailyTask.id).label("total"),
            func.sum(case((DailyTask.status == _COMPLETED_TASK_STATUS, 1), else_=0)).label(
                "completed"
            ),
        )
        .filter(
            DailyTask.patient_id.in_(patient_ids),
            DailyTask.scheduled_date >= progress_window_start,
        )
        .group_by(DailyTask.patient_id)
        .all()
    )
    progress_percent_by_patient: Dict[int, float] = {}
    task_totals_by_patient: Dict[int, int] = {}
    task_completed_by_patient: Dict[int, int] = {}
    for row in progress_rows:
        current_total = int(row.total or 0)
        current_completed = int(row.completed or 0)
        task_totals_by_patient[row.patient_id] = current_total
        task_completed_by_patient[row.patient_id] = current_completed
        progress_percent_by_patient[row.patient_id] = (
            round((current_completed / current_total) * 100, 1) if current_total > 0 else 0.0
        )

    last_activity_rows = (
        db.query(
            DailyTask.patient_id.label("patient_id"),
            func.max(
                func.coalesce(DailyTask.completed_at, DailyTask.started_at, DailyTask.created_at)
            ).label("last_activity_at"),
        )
        .filter(DailyTask.patient_id.in_(patient_ids))
        .group_by(DailyTask.patient_id)
        .all()
    )
    last_activity_by_patient: Dict[int, datetime | None] = {
        row.patient_id: row.last_activity_at for row in last_activity_rows
    }

    # Apply plan_status filter at the patient_id-set level before any decrypt
    # work happens. This keeps the search / pagination loops scanning only the
    # rows that actually match the requested status bucket.
    if plan_status:
        relevant_ids = [
            pid
            for pid in patient_ids
            if _normalize_registry_plan_status(
                latest_plan_by_patient[pid].status if pid in latest_plan_by_patient else None
            )
            == plan_status
        ]
    else:
        relevant_ids = list(patient_ids)

    base_filtered_query = (
        db.query(
            Patient.id.label("patient_id"),
            User.encrypted_full_name.label("patient_name"),
            User.encrypted_phone.label("patient_phone"),
            Patient.diagnosis.label("patient_diagnosis"),
        )
        .join(DoctorPatient, DoctorPatient.patient_id == Patient.id)
        .outerjoin(User, User.id == Patient.user_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
            Patient.enrollment_status == "active",
        )
    )

    trimmed_search = (search or "").strip()
    needle = trimmed_search.lower() if trimmed_search else None
    offset = (page - 1) * page_size

    # When no full-text search is in play, paginate at the SQL layer so we
    # only decrypt the page subset instead of every assigned patient. With
    # search, name/phone/diagnosis are Fernet-encrypted (no SQL ilike on
    # ciphertext); fall back to the legacy decrypt-then-filter path scoped
    # to the assigned set.
    filtered_rows: List
    if needle is None:
        page_ids = relevant_ids[offset : offset + page_size]
        filtered_rows = (
            base_filtered_query.filter(Patient.id.in_(page_ids)).order_by(Patient.id.asc()).all()
            if page_ids
            else []
        )
    else:
        filtered_rows = (
            base_filtered_query.filter(Patient.id.in_(relevant_ids))
            .order_by(Patient.id.asc())
            .all()
            if relevant_ids
            else []
        )
        filtered_rows = [
            r
            for r in filtered_rows
            if (r.patient_name and needle in r.patient_name.lower())
            or (r.patient_phone and needle in r.patient_phone.lower())
            or (r.patient_diagnosis and needle in r.patient_diagnosis.lower())
        ]

    filtered_rows.sort(key=lambda r: (r.patient_name or "", r.patient_id))

    if needle is not None:
        # Re-apply page slice on the matched set.
        filtered_rows = filtered_rows[offset : offset + page_size]

    paged_payload: List[dict] = []
    for row in filtered_rows:
        current_plan = latest_plan_by_patient.get(row.patient_id)
        normalized_status = _normalize_registry_plan_status(
            current_plan.status if current_plan else None
        )
        last_activity_at = last_activity_by_patient.get(row.patient_id)
        paged_payload.append(
            {
                "patient_id": row.patient_id,
                "patient_name": row.patient_name or f"Patient #{row.patient_id}",
                "diagnosis": (
                    current_plan.diagnosis
                    if current_plan and current_plan.diagnosis
                    else row.patient_diagnosis
                ),
                "doctor_name": doctor_name,
                "plan_status": normalized_status,
                "plan_status_raw": (
                    current_plan.status.lower() if current_plan and current_plan.status else None
                ),
                "progress_percent": progress_percent_by_patient.get(row.patient_id, 0.0),
                "last_activity_at": last_activity_at.isoformat() if last_activity_at else None,
                "last_activity_label": _humanize_relative_time(last_activity_at),
                "needs_attention": row.patient_id in attention_ids,
            }
        )

    # Aggregate metrics are derived from `relevant_ids` (post plan_status
    # filter, pre-search) so the totals stay stable across pages even when a
    # search term is set. Search narrows the visible page but does not narrow
    # the dashboard counters.
    metric_ids: Set[int] = set(relevant_ids)
    active_plans = sum(
        1
        for patient_id in metric_ids
        if (
            latest_plan_by_patient.get(patient_id)
            and (latest_plan_by_patient[patient_id].status or "").lower() in _ACTIVE_PLAN_STATUSES
        )
    )
    total_tasks = sum(task_totals_by_patient.get(patient_id, 0) for patient_id in metric_ids)
    completed_tasks = sum(task_completed_by_patient.get(patient_id, 0) for patient_id in metric_ids)
    recovery_rate = round((completed_tasks / total_tasks) * 100, 1) if total_tasks > 0 else 0.0
    active_today = 0
    if metric_ids:
        active_today = (
            db.query(func.count(func.distinct(DailyTask.patient_id)))
            .filter(
                DailyTask.patient_id.in_(list(metric_ids)),
                DailyTask.scheduled_date == clinic_today(),
                or_(DailyTask.status == _COMPLETED_TASK_STATUS, DailyTask.started_at.is_not(None)),
            )
            .scalar()
            or 0
        )

    total_filtered = len(relevant_ids)

    return {
        "metrics": {
            "total_patients": total_filtered,
            "active_plans": int(active_plans),
            "recovery_rate": float(recovery_rate),
            "active_today": int(active_today),
            "needs_attention_count": len(attention_ids & metric_ids),
        },
        "patients": paged_payload,
        "pagination": {"page": page, "page_size": page_size, "total": total_filtered},
    }


class DoctorPatientOverviewResponse(BaseModel):
    identity: PatientDetail
    # A section is null when it could not be built, and its name is in `errors`.
    chart: Optional[PatientChart] = None
    vitals: Optional[List[VitalSignResponse]] = None
    risk: Optional[PatientRiskScore] = None
    errors: List[str] = Field(default_factory=list)


@router.get("/patients/{patient_id}/overview", response_model=DoctorPatientOverviewResponse)
def get_doctor_patient_overview(
    patient_id: int,
    lang: Optional[str] = Query(default=None),
    vitals_limit: int = Query(default=20, ge=1, le=100),
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient 360 in one call: the reads the screen made, with access checked once.

    Access is exactly `/doctor-patient/patient/{id}`'s: 404 for a patient not
    enrolled in this clinic, 403 for one this doctor is not assigned to. Each
    section is built by the function its own endpoint uses, so the screen
    cannot disagree with them. A section that fails comes back null and is
    named in `errors` instead of failing the screen. Each runs in a SAVEPOINT:
    on Postgres one failed statement aborts the transaction, and without the
    savepoint every later section would fail with it.
    """
    doctor_user_id = get_user_id_as_int(current_user)
    patient = get_patient_or_404(db, patient_id, clinic_id)
    link = verify_doctor_owns_patient(db, doctor_user_id, patient.id, clinic_id)
    identity = patient_detail(patient, link)
    errors: List[str] = []

    def section(name, build):
        try:
            with db.begin_nested():
                return build()
        except Exception:
            logger.exception("Doctor overview: %s failed for patient %s", name, patient.id)
            errors.append(name)
            return None

    chart = section(
        "chart",
        lambda: build_patient_chart(db, patient, clinic_id, doctor_id=doctor_user_id, lang=lang),
    )
    vitals = section("vitals", lambda: recent_vitals(db, patient.id, vitals_limit))
    risk = section(
        "risk",
        lambda: _compute_risk_score(db, patient.id, identity.name or f"Patient #{patient.id}"),
    )
    return {"identity": identity, "chart": chart, "vitals": vitals, "risk": risk, "errors": errors}
