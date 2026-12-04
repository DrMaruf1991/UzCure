"""Admin-only endpoints for moderation and platform oversight."""

import logging
from datetime import date, datetime, timedelta, timezone
from typing import List, Literal, Optional

from app.api.deps import get_user_id_as_int, require_admin
from app.core.config import settings
from app.core.encryption import hash_field
from app.core.exception_handler import AppException
from app.core.messages import MessageKey
from app.core.otp_service import otp_service
from app.services.admin_audit import record_admin_action
from app.services.doctor_specialty import (
    NoPendingSpecialtyChange,
    assign_specialty,
    confirm_declared_specialty,
    pending_change_payload,
    pending_specialty_change,
    pending_specialty_changes,
    public_specialty,
    resolve_specialty_change,
)
from app.services.specialty_domains import SPECIALTY_DOMAINS
from app.db.database import get_db
from app.models.ai_audit_log import AIAuditLog
from app.models.clinic import Clinic
from app.models.daily_task import DailyTask
from app.models.doctor import Doctor, DoctorSpecialtyAudit
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.llm_usage_log import LLMUsageLog
from app.models.provider_credit_topup import ProviderCreditTopup
from app.models.patient import Patient
from app.models.pending_registration import PendingRegistration
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from app.models.password_setup_token import PasswordSetupToken
from app.domain.plan.lifecycle import PlanStatus
from app.schemas.auth import TemporaryCredentialsResponse
from app.schemas.clinic_admin import (
    DoctorSpecialtyAssignRequest,
    DoctorSpecialtyResponse,
    DoctorSpecialtyReviewRequest,
    DoctorVerificationRequest as ClinicDoctorVerificationRequest,
    PendingSpecialtyChange,
)
from app.services.llm_router import get_llm_router
from app.services.sms_async import enqueue_sms
from app.services.temporary_password import issue_temporary_password, revoke_all_sessions
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Integer, and_, func, or_
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

router = APIRouter()
logger = logging.getLogger(__name__)


class DoctorVerificationRequest(ClinicDoctorVerificationRequest):
    doctor_user_id: int


class DoctorListResponse(BaseModel):
    doctor_user_id: int  # User table ID - use this for verify endpoint
    doctor_id: Optional[int] = None  # Doctor table ID
    phone: Optional[str]
    full_name: Optional[str]
    is_verified: bool
    verified_at: Optional[datetime]
    created_at: Optional[datetime]
    active_patients: int = 0
    plans: int = 0
    # An admin was approving doctors BLIND: the payload carried no profession
    # at all, so "verify this doctor" could not mean "verify they are the
    # cardiologist they claim to be". These are what the verification decision
    # is actually about, and what the evidence feed keys off afterwards.
    specialty: Optional[str] = None
    subspecialties: List[str] = []
    # The system admin confirms specialties and reviews change requests (ADD-SPEC-010), so the
    # list says where each doctor's specialty stands and what a pending request asks for.
    specialty_status: Optional[str] = None
    pending_specialty_change: Optional[PendingSpecialtyChange] = None

    model_config = ConfigDict(from_attributes=True)


class DoctorListPaginatedResponse(BaseModel):
    total: int
    page: int
    limit: int
    total_pages: int
    doctors: List[DoctorListResponse]


class DoctorVerificationResponse(BaseModel):
    status: str
    doctor_user_id: int
    is_verified: bool
    verified_at: Optional[datetime]
    verified_by: Optional[int]
    license_number: Optional[str] = None
    license_expires_at: Optional[date] = None


class UserStatsResponse(BaseModel):
    total_users: int
    total_patients: int
    total_doctors: int
    verified_doctors: int
    pending_doctors: int
    total_admins: int


class AdminDashboardResponse(BaseModel):
    stats: UserStatsResponse
    pending_doctors: List[DoctorListResponse]
    verified_doctors: List[DoctorListResponse]
    generated_at: datetime


class UserListResponse(BaseModel):
    id: int
    phone: Optional[str]
    role: str
    full_name: Optional[str]
    created_at: Optional[datetime]
    is_verified: Optional[bool] = None


class AdminDoctorDetailResponse(BaseModel):
    doctor_user_id: int
    doctor_profile_id: Optional[int] = None
    full_name: Optional[str]
    phone: Optional[str]
    is_active: bool
    specialty: Optional[str] = None
    specialty_status: Optional[str] = None
    pending_specialty_change: Optional[PendingSpecialtyChange] = None
    bio: Optional[str] = None
    experience_years: Optional[int] = None
    portfolio_summary: Optional[str] = None
    public_slug: Optional[str] = None
    is_verified: bool
    verified_at: Optional[datetime] = None
    verified_by_user_id: Optional[int] = None
    is_public_profile: bool
    review_count: int
    rating_avg: Optional[float] = None
    active_patients: int = 0
    active_plans: int = 0
    completed_plans: int = 0
    in_progress_plans: int = 0
    rejected_plans: int = 0
    total_patients_assigned: int = 0
    paused_patients: int = 0
    ended_patient_episodes: int = 0
    discharged_patients: int = 0
    approved_plans_last_30_days: int = 0
    completed_tasks_last_30_days: int = 0
    revenue_total_uzs: float = 0.0
    revenue_monthly_recurring_uzs: float = 0.0
    revenue_growth_percent: float = 0.0
    revenue_balance_uzs: float = 0.0
    revenue_monthly_change_uzs: float = 0.0
    memberships: List[dict] = Field(default_factory=list)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class AdminDoctorUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    is_active: Optional[bool] = None
    specialty: Optional[str] = None
    bio: Optional[str] = None
    experience_years: Optional[int] = None
    portfolio_summary: Optional[str] = None
    public_slug: Optional[str] = None
    is_public_profile: Optional[bool] = None
    is_verified: Optional[bool] = None


class AdminUserDetailResponse(BaseModel):
    id: int
    full_name: Optional[str]
    phone: Optional[str]
    role: str
    is_active: bool
    phone_verified: bool
    created_at: Optional[datetime]
    updated_at: Optional[datetime]
    doctor_profile: Optional[dict] = None


class AdminUserUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    role: Optional[Literal["admin", "doctor", "patient", "clinic_admin"]] = None
    is_active: Optional[bool] = None


class AdminPatientItemResponse(BaseModel):
    """The administrative view of an enrollment: identity, contact, clinic and
    enrollment state. No diagnosis, plans, medications or notes -- system
    administration is not clinical access (app/api/deps/patient_access.py)."""

    patient_id: int
    user_id: Optional[int] = None
    clinic_id: int
    full_name: Optional[str] = None
    phone: Optional[str] = None
    enrollment_status: str
    is_active: bool
    enrolled_at: Optional[datetime] = None
    discharged_at: Optional[datetime] = None
    sms_dispatched: bool = False


class AdminPatientListResponse(BaseModel):
    total: int
    patients: List[AdminPatientItemResponse]


class AdminPatientCreateRequest(BaseModel):
    # No diagnosis: enrolment is administrative; the diagnosis is entered by
    # the treating doctor. Unknown fields are refused (422) so a client that
    # still sends one learns that, instead of having it silently dropped.
    model_config = ConfigDict(extra="forbid")

    clinic_id: int
    full_name: str
    phone: str


class AdminPatientUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clinic_id: Optional[int] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    enrollment_status: Optional[Literal["active", "paused", "discharged"]] = None
    is_active: Optional[bool] = None


class ClinicsOverviewSummaryResponse(BaseModel):
    total_clinics: int
    active_clinics: int
    total_patients: int
    total_doctors: int
    city_coverage: int


class ClinicOverviewItemResponse(BaseModel):
    clinic_id: int
    name: str
    city: Optional[str]
    # Active members whose account is an active doctor (clinic administrators excluded).
    doctor_count: int
    clinic_admin_count: int
    patient_count: int
    is_active: bool
    status: str


class ClinicsOverviewResponse(BaseModel):
    summary: ClinicsOverviewSummaryResponse
    clinics: List[ClinicOverviewItemResponse]


class AIModelVersionItemResponse(BaseModel):
    model_version: str
    status: str
    plans_created: int
    avg_confidence_pct: float
    last_used_at: Optional[datetime]


class AIMetricsResponse(BaseModel):
    plans_created: int
    avg_confidence_pct: float
    hallucination_rate_pct: float
    avg_response_time_ms: float
    active_model_version: Optional[str]
    model_versions: List[AIModelVersionItemResponse]


class ProviderStatusItemResponse(BaseModel):
    provider: str
    # healthy | warning | degraded | unobserved (no call in the window: nothing measured)
    status: str
    latency_ms: float
    # None when the window holds no call: absence of evidence is not 100 % uptime.
    uptime_pct: Optional[float]
    calls: int
    failures: int
    error_rate_pct: Optional[float]
    total_tokens: int
    total_cost_usd: float
    models_used: List[str]
    last_error: Optional[str]
    last_used_at: Optional[datetime]


class ProviderSummaryResponse(BaseModel):
    providers: List[ProviderStatusItemResponse]
    # None when no provider made a call in the window.
    overall_uptime_pct: Optional[float]
    total_cost_usd: float
    total_tokens: int
    failover_count: int
    generated_at: datetime


class AuditEventResponse(BaseModel):
    audit_id: str
    timestamp: datetime
    action_type: str
    status: str
    severity: str
    model_name: Optional[str]
    requires_review: bool
    latency_seconds: Optional[float]


class AuditSummaryResponse(BaseModel):
    total_events: int
    warnings_on_page: int
    critical_events: int
    page: int
    limit: int
    events: List[AuditEventResponse]


class AdminAuditEventResponse(BaseModel):
    """One governed administrative audit row. PHI-safe: no ip_address, no free text."""

    id: int
    timestamp: Optional[datetime] = Field(description="UTC instant (ISO 8601 with offset)")
    event_type: str
    actor_id: Optional[int]
    actor_role: Optional[str]
    resource_type: Optional[str]
    resource_id: Optional[str]
    action: str
    success: bool
    clinic_id: Optional[int]
    detail_redacted: dict[str, str]


class AdminAuditEventsResponse(BaseModel):
    total: int
    page: int
    limit: int
    events: List[AdminAuditEventResponse]


class UserManagementSummaryResponse(BaseModel):
    total_users: int
    active_users: int
    invited_users: int
    suspended_users: int


class UserManagementItemResponse(BaseModel):
    id: int
    full_name: Optional[str]
    phone: Optional[str]
    role: str
    status: str
    is_active: bool
    created_at: Optional[datetime]


class UserManagementPaginationResponse(BaseModel):
    total: int
    page: int
    limit: int
    total_pages: int


class UserManagementResponse(BaseModel):
    summary: UserManagementSummaryResponse
    users: List[UserManagementItemResponse]
    pagination: UserManagementPaginationResponse


class AdminOverviewSummaryResponse(BaseModel):
    total_clinics: int
    total_users: int
    plans_created: int
    system_uptime_pct: Optional[float]


class AdminAIEfficiencyResponse(BaseModel):
    avg_confidence_pct: float
    hallucination_rate_pct: float
    avg_response_time_ms: float
    model_version: Optional[str]


class AdminOverviewResponse(BaseModel):
    summary: AdminOverviewSummaryResponse
    clinics: List[ClinicOverviewItemResponse]
    ai_efficiency: AdminAIEfficiencyResponse
    provider_status: List[ProviderStatusItemResponse]
    generated_at: datetime


def _get_doctors_by_verification(
    db: Session,
    *,
    is_verified: bool,
    page: Optional[int] = None,
    limit: Optional[int] = None,
) -> List[DoctorListResponse] | DoctorListPaginatedResponse:
    if is_verified:
        query = (
            db.query(User, Doctor)
            .join(Doctor, Doctor.user_id == User.id)
            .filter(
                User.role == "doctor",
                User.is_active.is_(True),
                Doctor.is_verified.is_(True),
            )
            .order_by(Doctor.verified_at.desc())
        )
    else:
        # Pending doctors include:
        # 1) doctors table row exists with is_verified=false
        # 2) role=doctor users that do not yet have a doctors row (backfill pending)
        query = (
            db.query(User, Doctor)
            .outerjoin(Doctor, Doctor.user_id == User.id)
            .filter(
                User.role == "doctor",
                User.is_active.is_(True),
                or_(Doctor.id.is_(None), Doctor.is_verified.is_(False)),
            )
            .order_by(User.created_at.desc())
        )

    total = query.count()
    if page is not None and limit is not None:
        safe_page = max(1, page)
        safe_limit = max(1, min(limit, 200))
        offset = (safe_page - 1) * safe_limit
        rows = query.offset(offset).limit(safe_limit).all()
    else:
        safe_page = 1
        safe_limit = total if total > 0 else 1
        rows = query.all()
    doctor_user_ids = [user.id for user, _ in rows]

    # Declared subspecialties live on DoctorEBPreferences, which is what the
    # doctor actually filled in. One query for the page, not one per row.
    _subspecialties_by_doctor: dict = {}
    try:
        from app.models.eb_notification import DoctorEBPreferences

        _doctor_ids = [d.id for _u, d in rows if d is not None]
        if _doctor_ids:
            for _p in (
                db.query(DoctorEBPreferences)
                .filter(DoctorEBPreferences.doctor_id.in_(_doctor_ids))
                .all()
            ):
                _subspecialties_by_doctor[_p.doctor_id] = [
                    s for s in (_p.subspecialties or []) if isinstance(s, str) and s.strip()
                ]
    except Exception:  # noqa: BLE001 - preferences must never break the admin list
        _subspecialties_by_doctor = {}

    pending_by_doctor = pending_specialty_changes(db, [d.id for _u, d in rows if d is not None])

    active_patients_by_doctor: dict[int, int] = {}
    plans_by_doctor: dict[int, int] = {}
    if doctor_user_ids:
        active_patient_rows = (
            db.query(
                DoctorPatient.doctor_id,
                func.count(func.distinct(DoctorPatient.patient_id)),
            )
            .filter(
                DoctorPatient.doctor_id.in_(doctor_user_ids),
                DoctorPatient.status == "active",
                DoctorPatient.episode_ended_at.is_(None),
            )
            .group_by(DoctorPatient.doctor_id)
            .all()
        )
        active_patients_by_doctor = {
            doctor_id: active_patients for doctor_id, active_patients in active_patient_rows
        }

        plan_rows = (
            db.query(
                RehabPlan.doctor_id,
                func.count(RehabPlan.id),
            )
            .filter(RehabPlan.doctor_id.in_(doctor_user_ids))
            .group_by(RehabPlan.doctor_id)
            .all()
        )
        plans_by_doctor = {
            doctor_id: plan_count for doctor_id, plan_count in plan_rows if doctor_id is not None
        }

    doctors = [
        DoctorListResponse(
            doctor_user_id=user.id,
            specialty=public_specialty(doctor.specialty if doctor else None),
            subspecialties=_subspecialties_by_doctor.get(doctor.id if doctor else None, []),
            specialty_status=getattr(doctor, "specialty_status", None),
            pending_specialty_change=pending_change_payload(
                pending_by_doctor.get(doctor.id) if doctor else None
            ),
            doctor_id=getattr(doctor, "id", None),
            phone=user.phone,
            full_name=user.full_name,
            is_verified=bool(getattr(doctor, "is_verified", False)),
            verified_at=getattr(doctor, "verified_at", None),
            created_at=user.created_at,
            active_patients=active_patients_by_doctor.get(user.id, 0),
            plans=plans_by_doctor.get(user.id, 0),
        )
        for user, doctor in rows
    ]
    if page is not None and limit is not None:
        total_pages = ((total - 1) // safe_limit + 1) if total > 0 else 0
        return DoctorListPaginatedResponse(
            total=int(total),
            page=safe_page,
            limit=safe_limit,
            total_pages=total_pages,
            doctors=doctors,
        )
    return doctors


def _to_percent(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round((numerator / denominator) * 100, 2)


def _is_true_flag(value: Optional[str]) -> bool:
    if value is None:
        return False
    return str(value).strip().lower() == "true"


def _parse_confidence_percent(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    raw = str(value).strip().lower().replace("%", "")
    named_levels = {
        "very_high": 95.0,
        "high": 85.0,
        "medium": 70.0,
        "low": 55.0,
        "very_low": 35.0,
    }
    if raw in named_levels:
        return named_levels[raw]
    try:
        parsed = float(raw)
    except ValueError:
        return None
    if 0 <= parsed <= 1:
        parsed *= 100
    if parsed < 0:
        return 0.0
    if parsed > 100:
        return 100.0
    return round(parsed, 2)


def _build_clinics_overview(
    db: Session, *, clinic_limit: Optional[int] = None
) -> ClinicsOverviewResponse:
    clinics = db.query(Clinic).order_by(Clinic.created_at.desc()).all()

    patient_rows = (
        db.query(Patient.clinic_id, func.count(Patient.id))
        .filter(Patient.enrollment_status == "active")
        .group_by(Patient.clinic_id)
        .all()
    )
    from app.services.clinic_membership_counts import (
        active_clinic_admin_counts,
        active_doctor_counts,
    )

    patient_counts = {clinic_id: count for clinic_id, count in patient_rows}
    doctor_counts = active_doctor_counts(db)
    clinic_admin_counts = active_clinic_admin_counts(db)

    clinic_items: List[ClinicOverviewItemResponse] = []
    for clinic in clinics:
        doctor_count = int(doctor_counts.get(clinic.id, 0))
        patient_count = int(patient_counts.get(clinic.id, 0))
        clinic_items.append(
            ClinicOverviewItemResponse(
                clinic_id=clinic.id,
                name=clinic.name,
                city=clinic.city,
                doctor_count=doctor_count,
                clinic_admin_count=int(clinic_admin_counts.get(clinic.id, 0)),
                patient_count=patient_count,
                is_active=bool(clinic.is_active),
                status="active" if clinic.is_active else "inactive",
            )
        )

    visible_clinics = clinic_items if clinic_limit is None else clinic_items[:clinic_limit]
    summary = ClinicsOverviewSummaryResponse(
        total_clinics=len(clinic_items),
        active_clinics=sum(1 for item in clinic_items if item.is_active),
        total_patients=sum(item.patient_count for item in clinic_items),
        total_doctors=sum(item.doctor_count for item in clinic_items),
        city_coverage=len({item.city for item in clinic_items if item.city}),
    )
    return ClinicsOverviewResponse(summary=summary, clinics=visible_clinics)


def _build_ai_metrics(db: Session) -> AIMetricsResponse:
    plans_created = db.query(RehabPlan).count()
    avg_latency_seconds = db.query(func.avg(AIAuditLog.latency_seconds)).scalar() or 0.0
    avg_response_time_ms = round(float(avg_latency_seconds) * 1000, 2)

    audit_total = db.query(AIAuditLog).count()
    risky_audit_events = (
        db.query(AIAuditLog)
        .filter(
            or_(
                AIAuditLog.status.in_(["failed", "rejected"]),
                AIAuditLog.requires_review == "true",
            )
        )
        .count()
    )
    hallucination_rate_pct = _to_percent(risky_audit_events, audit_total)

    confidence_values = []
    confidence_rows = (
        db.query(RehabPlan.ai_confidence_level)
        .filter(RehabPlan.ai_confidence_level.isnot(None))
        .order_by(RehabPlan.created_at.desc())
        .limit(5000)
        .all()
    )
    for (value,) in confidence_rows:
        parsed = _parse_confidence_percent(value)
        if parsed is not None:
            confidence_values.append(parsed)
    avg_confidence_pct = (
        round(sum(confidence_values) / len(confidence_values), 2) if confidence_values else 0.0
    )

    active_model_row = (
        db.query(RehabPlan.engine_version)
        .filter(RehabPlan.engine_version.isnot(None))
        .order_by(RehabPlan.created_at.desc())
        .first()
    )
    active_model_version = active_model_row[0] if active_model_row else None

    confidence_by_version: dict[str, list[float]] = {}
    version_conf_rows = (
        db.query(RehabPlan.engine_version, RehabPlan.ai_confidence_level)
        .filter(
            RehabPlan.engine_version.isnot(None),
            RehabPlan.ai_confidence_level.isnot(None),
        )
        .order_by(RehabPlan.created_at.desc())
        .limit(8000)
        .all()
    )
    for version, confidence in version_conf_rows:
        parsed = _parse_confidence_percent(confidence)
        if parsed is None:
            continue
        confidence_by_version.setdefault(version, []).append(parsed)

    version_rows = (
        db.query(
            RehabPlan.engine_version,
            func.count(RehabPlan.id),
            func.max(RehabPlan.created_at),
        )
        .filter(RehabPlan.engine_version.isnot(None))
        .group_by(RehabPlan.engine_version)
        .order_by(func.max(RehabPlan.created_at).desc())
        .limit(20)
        .all()
    )

    model_versions: List[AIModelVersionItemResponse] = []
    for version, plans_count, last_used_at in version_rows:
        values = confidence_by_version.get(version, [])
        version_avg_conf = round(sum(values) / len(values), 2) if values else 0.0
        version_status = "active" if version == active_model_version else "retired"
        model_versions.append(
            AIModelVersionItemResponse(
                model_version=version,
                status=version_status,
                plans_created=int(plans_count or 0),
                avg_confidence_pct=version_avg_conf,
                last_used_at=last_used_at,
            )
        )

    return AIMetricsResponse(
        plans_created=plans_created,
        avg_confidence_pct=avg_confidence_pct,
        hallucination_rate_pct=hallucination_rate_pct,
        avg_response_time_ms=avg_response_time_ms,
        active_model_version=active_model_version,
        model_versions=model_versions,
    )


def _build_provider_summary(db: Session, *, days: int = 30) -> ProviderSummaryResponse:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    usage_rows = (
        db.query(
            LLMUsageLog.provider,
            func.count(LLMUsageLog.id),
            func.avg(LLMUsageLog.latency_ms),
            func.sum(func.cast(LLMUsageLog.success == False, Integer)),
            func.sum(LLMUsageLog.total_tokens),
            func.sum(LLMUsageLog.estimated_cost_usd),
        )
        .filter(LLMUsageLog.created_at >= cutoff)
        .group_by(LLMUsageLog.provider)
        .all()
    )
    usage_by_provider = {
        provider: {
            "calls": int(calls or 0),
            "avg_latency_ms": float(avg_latency or 0),
            "failures": int(failures or 0),
            "total_tokens": int(total_tokens or 0),
            "total_cost_usd": float(total_cost or 0),
        }
        for provider, calls, avg_latency, failures, total_tokens, total_cost in usage_rows
    }

    # Per-provider: models used, last error, last used
    models_by_provider: dict[str, List[str]] = {}
    last_error_by_provider: dict[str, Optional[str]] = {}
    last_used_by_provider: dict[str, Optional[datetime]] = {}

    model_rows = (
        db.query(LLMUsageLog.provider, LLMUsageLog.model)
        .filter(LLMUsageLog.created_at >= cutoff)
        .distinct()
        .all()
    )
    for provider, model in model_rows:
        models_by_provider.setdefault(provider, []).append(model)

    error_rows = (
        db.query(LLMUsageLog.provider, LLMUsageLog.error_message, LLMUsageLog.created_at)
        .filter(LLMUsageLog.created_at >= cutoff, LLMUsageLog.success.is_(False))
        .order_by(LLMUsageLog.created_at.desc())
        .all()
    )
    for provider, error_msg, _ in error_rows:
        if provider not in last_error_by_provider:
            last_error_by_provider[provider] = error_msg

    last_used_rows = (
        db.query(LLMUsageLog.provider, func.max(LLMUsageLog.created_at))
        .filter(LLMUsageLog.created_at >= cutoff)
        .group_by(LLMUsageLog.provider)
        .all()
    )
    for provider, last_used in last_used_rows:
        last_used_by_provider[provider] = last_used

    failover_count = (
        db.query(func.count(LLMUsageLog.id))
        .filter(
            LLMUsageLog.created_at >= cutoff,
            LLMUsageLog.failover_chain.isnot(None),
        )
        .scalar()
        or 0
    )

    # PLAN_CHAIN_MARKER_admin
    router_stats = get_llm_router().stats
    configured = list(router_stats.get("providers", []))
    circuit_breakers = dict(router_stats.get("circuit_breakers", {}))
    # Merge the plan-generation chain's breakers so per-provider status here
    # also covers the generation path. Same shape (get_status()); the is_open
    # key now exists for both surfaces.
    try:
        from app.features.plan_generation.infrastructure.llm_factory import (
            get_plan_chain_status,
        )

        for _name, _st in get_plan_chain_status().items():
            circuit_breakers.setdefault(_name, _st)
    except Exception:
        pass
    provider_names = sorted(set(configured + list(usage_by_provider.keys())))

    provider_items: List[ProviderStatusItemResponse] = []
    total_calls = 0
    total_successful = 0
    grand_total_cost = 0.0
    grand_total_tokens = 0
    for provider in provider_names:
        usage = usage_by_provider.get(
            provider,
            {
                "calls": 0,
                "avg_latency_ms": 0.0,
                "failures": 0,
                "total_tokens": 0,
                "total_cost_usd": 0.0,
            },
        )
        calls = int(usage["calls"])
        failures = int(usage["failures"])
        successful = max(calls - failures, 0)
        # A provider with no call in the window was never measured: its uptime
        # and error rate are unknown, not 100 % and 0 %. An open circuit or a
        # held dispatch gate is observed state and still reports degraded.
        uptime_pct = _to_percent(successful, calls) if calls else None
        error_rate_pct = _to_percent(failures, calls) if calls else None
        breaker = circuit_breakers.get(provider, {})
        is_open = bool(breaker.get("is_open", False))
        if is_open:
            status_value = "degraded"
        elif uptime_pct is None:
            status_value = "unobserved"
        elif uptime_pct < 95.0:
            status_value = "degraded"
        elif uptime_pct < 99.0:
            status_value = "warning"
        else:
            status_value = "healthy"

        provider_items.append(
            ProviderStatusItemResponse(
                provider=provider,
                status=status_value,
                latency_ms=round(float(usage["avg_latency_ms"]), 2),
                uptime_pct=uptime_pct,
                calls=calls,
                failures=failures,
                error_rate_pct=round(error_rate_pct, 2) if error_rate_pct is not None else None,
                total_tokens=int(usage["total_tokens"]),
                total_cost_usd=round(float(usage["total_cost_usd"]), 4),
                models_used=sorted(set(models_by_provider.get(provider, []))),
                last_error=last_error_by_provider.get(provider),
                last_used_at=last_used_by_provider.get(provider),
            )
        )
        total_calls += calls
        total_successful += successful
        grand_total_cost += float(usage["total_cost_usd"])
        grand_total_tokens += int(usage["total_tokens"])

    overall_uptime_pct = _to_percent(total_successful, total_calls) if total_calls else None
    return ProviderSummaryResponse(
        providers=provider_items,
        overall_uptime_pct=overall_uptime_pct,
        total_cost_usd=round(grand_total_cost, 4),
        total_tokens=grand_total_tokens,
        failover_count=int(failover_count),
        generated_at=datetime.now(timezone.utc),
    )


def _classify_audit_severity(log: AIAuditLog) -> str:
    if log.status in {"failed", "rejected"}:
        return "critical"
    if _is_true_flag(log.requires_review) or log.status == "pending_review":
        return "warning"
    return "info"


def _classify_user_status(user: User) -> str:
    if not user.is_active:
        return "suspended"
    if not user.phone_verified and not user.hashed_password:
        return "invited"
    return "active"


def _normalize_uz_phone(raw_phone: str) -> str:
    cleaned = otp_service.clean_phone(raw_phone)
    if not cleaned.isdigit() or len(cleaned) < 9:
        raise AppException.bad_request(MessageKey.INVALID_PHONE_NUMBER)
    if len(cleaned) > 12:
        cleaned = cleaned[-12:]
    if len(cleaned) == 9:
        cleaned = f"998{cleaned}"
    if len(cleaned) != 12 or not cleaned.startswith("998"):
        raise AppException.bad_request(MessageKey.INVALID_PHONE_FORMAT_UZ)
    return f"+{cleaned}"


def _build_admin_patient_item(patient: Patient, user: Optional[User]) -> AdminPatientItemResponse:
    return AdminPatientItemResponse(
        patient_id=patient.id,
        user_id=patient.user_id,
        clinic_id=patient.clinic_id,
        full_name=user.full_name if user else None,
        phone=user.phone if user else None,
        enrollment_status=patient.enrollment_status,
        is_active=bool(user.is_active) if user else False,
        enrolled_at=patient.enrolled_at,
        discharged_at=patient.discharged_at,
    )


def _get_user_stats(db: Session) -> UserStatsResponse:
    total_users = db.query(User).filter(User.is_active.is_(True)).count()
    total_patients = db.query(User).filter(User.role == "patient", User.is_active.is_(True)).count()
    total_doctors = db.query(User).filter(User.role == "doctor", User.is_active.is_(True)).count()
    verified_doctors = (
        db.query(Doctor)
        .join(User, Doctor.user_id == User.id)
        .filter(
            User.role == "doctor",
            User.is_active.is_(True),
            Doctor.is_verified.is_(True),
        )
        .count()
    )
    total_admins = db.query(User).filter(User.role == "admin", User.is_active.is_(True)).count()
    return UserStatsResponse(
        total_users=total_users,
        total_patients=total_patients,
        total_doctors=total_doctors,
        verified_doctors=verified_doctors,
        pending_doctors=max(total_doctors - verified_doctors, 0),
        total_admins=total_admins,
    )


@router.get("/panel/metrics", response_model=AdminOverviewResponse)
def get_admin_overview(
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    clinics_overview = _build_clinics_overview(db, clinic_limit=10)
    ai_metrics = _build_ai_metrics(db)
    provider_summary = _build_provider_summary(db)
    total_users = db.query(User).filter(User.is_active.is_(True)).count()

    return AdminOverviewResponse(
        summary=AdminOverviewSummaryResponse(
            total_clinics=clinics_overview.summary.total_clinics,
            total_users=total_users,
            plans_created=ai_metrics.plans_created,
            system_uptime_pct=provider_summary.overall_uptime_pct,
        ),
        clinics=clinics_overview.clinics,
        ai_efficiency=AdminAIEfficiencyResponse(
            avg_confidence_pct=ai_metrics.avg_confidence_pct,
            hallucination_rate_pct=ai_metrics.hallucination_rate_pct,
            avg_response_time_ms=ai_metrics.avg_response_time_ms,
            model_version=ai_metrics.active_model_version,
        ),
        provider_status=provider_summary.providers,
        generated_at=datetime.now(timezone.utc),
    )


@router.get("/doctors/pending", response_model=DoctorListPaginatedResponse)
def list_pending_doctors(
    page: int = 1,
    limit: int = 20,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    return _get_doctors_by_verification(
        db,
        is_verified=False,
        page=page,
        limit=limit,
    )


@router.get("/doctors/verified", response_model=DoctorListPaginatedResponse)
def list_verified_doctors(
    page: int = 1,
    limit: int = 20,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    return _get_doctors_by_verification(
        db,
        is_verified=True,
        page=page,
        limit=limit,
    )


@router.get("/doctors/specialty-reviews", response_model=DoctorListPaginatedResponse)
def list_doctor_specialty_reviews(
    page: int = 1,
    limit: int = 20,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    """Doctors whose specialty change request waits for the system admin (ADD-SPEC-010).

    One bounded page in SQL: the open requests (request_state, indexed with created_at),
    joined to the doctor and user, oldest request first, plus a separate count. External
    review F5: this used to fetch every audited doctor id, load every audit row of all of
    them, load every matching doctor, sort in Python and report page=1 with
    limit=len(result).

    Declared before GET /doctors/{doctor_id}, whose int path parameter would otherwise
    answer 422 for "specialty-reviews".
    """
    safe_page = max(1, page)
    safe_limit = max(1, min(limit, 200))
    open_requests = (
        db.query(DoctorSpecialtyAudit, Doctor, User)
        .join(Doctor, Doctor.id == DoctorSpecialtyAudit.doctor_id)
        .join(User, User.id == Doctor.user_id)
        .filter(DoctorSpecialtyAudit.request_state == "open", User.role == "doctor")
    )
    total = open_requests.count()
    rows = (
        open_requests.order_by(DoctorSpecialtyAudit.created_at.asc(), DoctorSpecialtyAudit.id.asc())
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
        .all()
    )
    doctors = [
        DoctorListResponse(
            doctor_user_id=user.id,
            doctor_id=doctor.id,
            phone=user.phone,
            full_name=user.full_name,
            is_verified=bool(doctor.is_verified),
            verified_at=doctor.verified_at,
            created_at=user.created_at,
            specialty=public_specialty(doctor.specialty),
            subspecialties=list(doctor.subspecialties or []),
            specialty_status=doctor.specialty_status,
            pending_specialty_change=pending_change_payload(request),
        )
        for request, doctor, user in rows
    ]
    return DoctorListPaginatedResponse(
        total=total,
        page=safe_page,
        limit=safe_limit,
        total_pages=(total + safe_limit - 1) // safe_limit,
        doctors=doctors,
    )


@router.get("/stats", response_model=UserStatsResponse)
def get_user_stats(
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    return _get_user_stats(db)


@router.get("/dashboard", response_model=AdminDashboardResponse)
def get_admin_dashboard(
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    return AdminDashboardResponse(
        stats=_get_user_stats(db),
        pending_doctors=_get_doctors_by_verification(db, is_verified=False),
        verified_doctors=_get_doctors_by_verification(db, is_verified=True),
        generated_at=datetime.now(timezone.utc),
    )


class AdminAnalyticsResponse(BaseModel):
    weeks: List[str]
    # Monday of each bucket in `time_zone`, ISO date. Prefer it over `weeks` labels.
    week_starts: List[date]
    time_zone: str
    new_users: List[int]
    plans_generated: List[int]
    generated_at: datetime


@router.get("/analytics/timeseries", response_model=AdminAnalyticsResponse)
def get_admin_analytics(
    weeks: int = 12,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    """Platform-wide weekly trends for the admin dashboard: new users and
    successfully-generated plans per week. Real counts from users.created_at and
    plan_generation_jobs.created_at — no synthetic data."""
    from app.core.db_time import session_time_zone
    from app.models.plan_generation_job import PlanGenerationJob
    from app.services.analytics_timeseries import (
        REPORTING_TZ_NAME,
        bucket_counts,
        clamp_weeks,
        week_labels,
        week_start_dates,
        week_starts,
    )

    n = clamp_weeks(weeks)
    now = datetime.now(timezone.utc)
    starts = week_starts(now, n)
    # users.created_at is `timestamp without time zone` in the migrated schema.
    naive_zone = session_time_zone(db)
    users_ts = [r[0] for r in db.query(User.created_at).filter(User.created_at >= starts[0]).all()]
    plans_ts = [
        r[0]
        for r in db.query(PlanGenerationJob.created_at)
        .filter(
            PlanGenerationJob.created_at >= starts[0],
            PlanGenerationJob.status == "succeeded",
        )
        .all()
    ]
    return AdminAnalyticsResponse(
        weeks=week_labels(starts),
        week_starts=week_start_dates(starts),
        time_zone=REPORTING_TZ_NAME,
        new_users=bucket_counts(users_ts, starts, naive_zone),
        plans_generated=bucket_counts(plans_ts, starts, naive_zone),
        generated_at=now,
    )


@router.get("/clinics/network", response_model=ClinicsOverviewResponse)
def get_clinics_overview(
    limit: int = 50,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    safe_limit = max(1, min(limit, 200))
    return _build_clinics_overview(db, clinic_limit=safe_limit)


@router.get("/ai/performance", response_model=AIMetricsResponse)
def get_ai_metrics(
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    return _build_ai_metrics(db)


@router.get("/providers/health", response_model=ProviderSummaryResponse)
def get_provider_summary(
    days: int = 30,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    bounded_days = max(1, min(days, 365))
    return _build_provider_summary(db, days=bounded_days)


_PROVIDER_DEFS = [
    ("claude", "Anthropic (Claude)", "ANTHROPIC_CREDIT_BALANCE_USD"),
    ("openai", "OpenAI (GPT-4.1)", "OPENAI_CREDIT_BALANCE_USD"),
    ("gemini", "Google (Gemini)", "GEMINI_CREDIT_BALANCE_USD"),
]


class ProviderTopupUpdate(BaseModel):
    amount_usd: float = Field(ge=0)
    note: Optional[str] = None


@router.get("/providers/balance", tags=["Admin"])
def get_provider_balances(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin()),
):
    """Return per-provider credit status.

    Top-up amount is admin-managed via `provider_credit_topups` (preferred)
    with the legacy `.env` `*_CREDIT_BALANCE_USD` value as a fallback for
    pre-migration installs. Spent is summed live from `llm_usage_log`.
    """

    def _parse_balance(val) -> float | None:
        if val is None:
            return None
        try:
            return float(str(val).replace("$", "").replace(",", "").strip())
        except (ValueError, TypeError):
            return None

    spent_by_provider: dict[str, dict[str, float | int]] = {}
    spent_query_degraded = False
    spent_query_error: str | None = None
    try:
        rows = (
            db.query(
                LLMUsageLog.provider,
                func.coalesce(func.sum(LLMUsageLog.estimated_cost_usd), 0.0).label("spent"),
                func.count(LLMUsageLog.id).label("calls"),
                func.coalesce(func.sum(LLMUsageLog.input_tokens), 0).label("in_tok"),
                func.coalesce(func.sum(LLMUsageLog.output_tokens), 0).label("out_tok"),
            )
            .group_by(LLMUsageLog.provider)
            .all()
        )
        for r in rows:
            spent_by_provider[(r.provider or "").lower()] = {
                "spent_usd": round(float(r.spent or 0.0), 4),
                "call_count": int(r.calls or 0),
                "input_tokens": int(r.in_tok or 0),
                "output_tokens": int(r.out_tok or 0),
            }
    except Exception as _spent_err:
        # Surface the failure instead of silently reporting "$0 spent" — that
        # misled admin into thinking balance was full when llm_usage_log was
        # unreachable. Response still 200; caller checks `degraded` flag.
        logger.warning(f"[admin/providers/balance] llm_usage_log query failed: {_spent_err}")
        spent_by_provider = {}
        spent_query_degraded = True
        spent_query_error = type(_spent_err).__name__

    topup_rows = db.query(ProviderCreditTopup).all()
    topup_by_provider: dict[str, ProviderCreditTopup] = {row.provider: row for row in topup_rows}

    def _build(provider_key: str, display: str) -> dict:
        topup = topup_by_provider.get(provider_key)
        topped_up = float(topup.amount_usd) if topup else 0.0
        spent_block = spent_by_provider.get(provider_key, {})
        spent = float(spent_block.get("spent_usd", 0.0))
        balance = round(topped_up - spent, 4)
        return {
            "provider": provider_key,
            "display_name": display,
            "topped_up_usd": topped_up,
            "spent_usd": spent,
            "balance_usd": balance,
            "call_count": int(spent_block.get("call_count", 0)),
            "input_tokens": int(spent_block.get("input_tokens", 0)),
            "output_tokens": int(spent_block.get("output_tokens", 0)),
            "topup_set_at": topup.updated_at.isoformat() if topup else None,
            "topup_note": topup.note if topup else None,
        }

    balances = [_build(p, d) for (p, d, _e) in _PROVIDER_DEFS]

    total_spent = round(sum(b["spent_usd"] for b in balances), 4)
    total_topped_up = round(sum(b["topped_up_usd"] for b in balances), 4)
    total_balance = round(total_topped_up - total_spent, 4)

    return {
        "balances": balances,
        "totals": {
            "topped_up_usd": total_topped_up,
            "spent_usd": total_spent,
            "balance_usd": total_balance,
        },
        "degraded": spent_query_degraded,
        "degraded_reason": spent_query_error,
        "note": (
            "topped_up_usd is set via POST /api/admin/providers/{provider}/topup; "
            "spent_usd is summed live from llm_usage_log; "
            "balance_usd = topped_up − spent. If admin hasn't recorded a top-up, "
            "topped_up shows 0 and balance reflects only negative spend. "
            "When degraded=true, spent values are stale and balance is unreliable."
        ),
    }


@router.post("/providers/{provider}/topup", tags=["Admin"])
def set_provider_topup(
    provider: str,
    payload: ProviderTopupUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
):
    """Record (or overwrite) the cumulative credit top-up for a provider.

    Admin enters the total USD they have added to the upstream provider
    account. The dashboard then reports `balance_usd = amount_usd − spent_usd`,
    where spent comes from `llm_usage_log` in real time.
    """
    provider_key = provider.lower().strip()
    valid_keys = {p for p, _, _ in _PROVIDER_DEFS}
    if provider_key not in valid_keys:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown provider '{provider}'. Allowed: {sorted(valid_keys)}",
        )
    if payload.amount_usd < 0:
        raise HTTPException(status_code=422, detail="amount_usd must be non-negative")

    row = db.query(ProviderCreditTopup).filter(ProviderCreditTopup.provider == provider_key).first()
    if row is None:
        row = ProviderCreditTopup(
            provider=provider_key,
            amount_usd=float(payload.amount_usd),
            note=payload.note,
            set_by_user_id=getattr(current_user, "id", None),
        )
        db.add(row)
    else:
        row.amount_usd = float(payload.amount_usd)
        row.note = payload.note
        row.set_by_user_id = getattr(current_user, "id", None)
    db.commit()
    db.refresh(row)
    record_admin_action(
        db,
        actor=current_user,
        action="topup",
        resource_type="provider",
        resource_id=row.provider,
        detail=f"set cumulative top-up to {float(row.amount_usd):.2f} USD",
    )
    return {
        "provider": row.provider,
        "amount_usd": float(row.amount_usd),
        "note": row.note,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.get("/audit/admin-events", response_model=AdminAuditEventsResponse)
def list_admin_audit_events(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    event_type: Optional[str] = Query(None, max_length=100),
    actor_role: Optional[str] = Query(None, max_length=50),
    actor_id: Optional[int] = Query(None, ge=1),
    resource_type: Optional[str] = Query(None, max_length=100),
    resource_id: Optional[str] = Query(None, max_length=100),
    success: Optional[bool] = None,
    date_from: Optional[datetime] = Query(None, description="Inclusive; naive = UTC"),
    date_to: Optional[datetime] = Query(None, description="Inclusive; naive = UTC"),
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    """The governed administrative audit trail (`audit_logs`): admin.*, auth.*, phi.read.*.

    System admin only. Newest first. Read-only (the trail is hash-chained; there is no
    update or delete route). See app/services/admin_audit_reader.py for the PHI rules.
    """
    from app.services.admin_audit_reader import list_admin_events

    return list_admin_events(
        db,
        page=page,
        limit=limit,
        event_type=event_type,
        actor_role=actor_role,
        actor_id=actor_id,
        resource_type=resource_type,
        resource_id=resource_id,
        success=success,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/audit/events", response_model=AuditSummaryResponse)
def get_audit_summary(
    page: int = 1,
    limit: int = 50,
    severity: str = "all",
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    safe_page = max(1, page)
    safe_limit = max(1, min(limit, 200))

    query = db.query(AIAuditLog).order_by(AIAuditLog.timestamp.desc())
    if severity == "warning":
        query = query.filter(
            or_(
                AIAuditLog.status == "pending_review",
                AIAuditLog.requires_review == "true",
            )
        )
    elif severity == "critical":
        query = query.filter(AIAuditLog.status.in_(["failed", "rejected"]))
    elif severity == "info":
        query = query.filter(
            and_(
                AIAuditLog.status.notin_(["failed", "rejected"]),
                or_(
                    AIAuditLog.requires_review.is_(None),
                    AIAuditLog.requires_review != "true",
                ),
                AIAuditLog.status != "pending_review",
            )
        )

    offset = (safe_page - 1) * safe_limit
    logs = query.offset(offset).limit(safe_limit).all()
    events = [
        AuditEventResponse(
            audit_id=log.audit_id,
            timestamp=log.timestamp,
            action_type=log.action_type,
            status=log.status,
            severity=_classify_audit_severity(log),
            model_name=log.model_name or log.model_version,
            requires_review=_is_true_flag(log.requires_review),
            latency_seconds=log.latency_seconds,
        )
        for log in logs
    ]

    total_events = db.query(AIAuditLog).count()
    critical_events = (
        db.query(AIAuditLog).filter(AIAuditLog.status.in_(["failed", "rejected"])).count()
    )
    warnings_on_page = sum(1 for event in events if event.severity == "warning")
    return AuditSummaryResponse(
        total_events=total_events,
        warnings_on_page=warnings_on_page,
        critical_events=critical_events,
        page=safe_page,
        limit=safe_limit,
        events=events,
    )


@router.get("/users/management", response_model=UserManagementResponse)
def get_users_overview(
    role: Optional[str] = None,
    account_status: Optional[Literal["active", "invited", "suspended"]] = Query(
        None, alias="status"
    ),
    search: Optional[str] = Query(None, min_length=1, max_length=120),
    page: int = 1,
    limit: int = 50,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    base_query = db.query(User)
    if role:
        base_query = base_query.filter(User.role == role)

    # PHI fields are encrypted at rest, so broad SQL LIKE searches would be
    # both ineffective and an invitation to weaken that boundary. The indexed
    # blind hashes support exact name/phone lookup; numeric input also finds an
    # opaque user id. The UI labels this honestly as exact search.
    if search:
        search_value = search.strip()
        search_conditions = [User.full_name_hash == hash_field(search_value)]
        try:
            search_conditions.append(
                User.phone_hash == hash_field(_normalize_uz_phone(search_value))
            )
        except (HTTPException, ValueError):
            pass
        if search_value.isdigit():
            search_conditions.append(User.id == int(search_value))
        base_query = base_query.filter(or_(*search_conditions))

    invited_condition = and_(
        User.is_active.is_(True),
        User.phone_verified.is_(False),
        User.hashed_password.is_(None),
    )
    if account_status == "active":
        base_query = base_query.filter(
            User.is_active.is_(True),
            or_(User.phone_verified.is_(True), User.hashed_password.is_not(None)),
        )
    elif account_status == "invited":
        base_query = base_query.filter(invited_condition)
    elif account_status == "suspended":
        base_query = base_query.filter(User.is_active.is_(False))
    total_users = base_query.count()
    invited_users = base_query.filter(invited_condition).count()
    suspended_users = base_query.filter(User.is_active.is_(False)).count()
    active_users = max(total_users - invited_users - suspended_users, 0)

    safe_page = max(1, page)
    safe_limit = max(1, min(limit, 200))
    users = (
        base_query.order_by(User.created_at.desc())
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
        .all()
    )
    user_items = [
        UserManagementItemResponse(
            id=user.id,
            full_name=user.full_name,
            phone=user.phone,
            role=user.role,
            status=_classify_user_status(user),
            is_active=user.is_active,
            created_at=user.created_at,
        )
        for user in users
    ]
    total_pages = ((total_users - 1) // safe_limit + 1) if total_users > 0 else 0
    return UserManagementResponse(
        summary=UserManagementSummaryResponse(
            total_users=total_users,
            active_users=active_users,
            invited_users=invited_users,
            suspended_users=suspended_users,
        ),
        users=user_items,
        pagination=UserManagementPaginationResponse(
            total=total_users,
            page=safe_page,
            limit=safe_limit,
            total_pages=total_pages,
        ),
    )


@router.post("/users/management", status_code=status.HTTP_410_GONE)
def create_user_from_admin(_: User = Depends(require_admin())):
    # Closed: it made doctors with no clinic membership and patients with no clinic
    # enrollment, who then saw nothing. Both clinic routes admit a platform admin.
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail=(
            "Users are created inside a clinic: POST /api/clinic/doctors or "
            "POST /api/clinic/patients with the clinic's X-Clinic-Slug header"
        ),
    )


# ============================================================================
# CLINIC ADMIN MANAGEMENT
# ============================================================================


class CreateClinicAdminRequest(BaseModel):
    """Create a new clinic admin user."""

    full_name: str
    phone: str
    clinic_id: int

    @field_validator("phone")
    @classmethod
    def validate_and_normalize_phone(cls, value: str) -> str:
        cleaned = otp_service.clean_phone(value)
        if not cleaned.isdigit() or len(cleaned) < 9:
            raise ValueError("Invalid phone number")
        if len(cleaned) > 12:
            cleaned = cleaned[-12:]
        if len(cleaned) == 9:
            cleaned = f"998{cleaned}"
        if len(cleaned) != 12 or not cleaned.startswith("998"):
            raise ValueError("Phone must be Uzbekistan format")
        return f"+{cleaned}"


class ClinicAdminResponse(BaseModel):
    """Clinic admin user info."""

    id: int
    full_name: Optional[str]
    phone: Optional[str]
    clinic_id: int
    clinic_name: Optional[str]
    is_active: bool
    created_at: Optional[datetime]
    sms_dispatched: bool = False

    model_config = ConfigDict(from_attributes=True)


class ClinicAdminCreatedResponse(ClinicAdminResponse, TemporaryCredentialsResponse):
    pass


class ClinicAdminListResponse(BaseModel):
    """List of clinic admins."""

    clinic_admins: List[ClinicAdminResponse]
    total: int
    page: int
    limit: int
    total_pages: int


class UpdateClinicAdminRequest(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    clinic_id: Optional[int] = None
    is_active: Optional[bool] = None


@router.get("/clinic-admins", response_model=ClinicAdminListResponse)
def list_clinic_admins(
    clinic_id: Optional[int] = None,
    page: int = 1,
    limit: int = 20,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin()),
):
    """List all clinic admins (optionally filtered by clinic)."""
    safe_page = max(1, page)
    safe_limit = max(1, min(limit, 200))
    offset = (safe_page - 1) * safe_limit

    users_query = db.query(User).filter(User.role == "clinic_admin")
    if clinic_id is not None:
        users_query = users_query.join(
            DoctorClinicMembership,
            DoctorClinicMembership.doctor_user_id == User.id,
        ).filter(DoctorClinicMembership.clinic_id == clinic_id)

    total = users_query.count()
    users = users_query.order_by(User.created_at.desc()).offset(offset).limit(safe_limit).all()
    user_ids = [user.id for user in users]

    memberships_by_user: dict[int, DoctorClinicMembership] = {}
    if user_ids:
        memberships_query = db.query(DoctorClinicMembership).filter(
            DoctorClinicMembership.doctor_user_id.in_(user_ids)
        )
        if clinic_id is not None:
            memberships_query = memberships_query.filter(
                DoctorClinicMembership.clinic_id == clinic_id
            )
        memberships = memberships_query.order_by(
            DoctorClinicMembership.is_primary_membership.desc(),
            DoctorClinicMembership.joined_at.desc(),
            DoctorClinicMembership.id.desc(),
        ).all()
        for membership in memberships:
            if membership.doctor_user_id not in memberships_by_user:
                memberships_by_user[membership.doctor_user_id] = membership

    clinic_ids = [
        membership.clinic_id
        for membership in memberships_by_user.values()
        if membership.clinic_id is not None
    ]
    clinic_map = {}
    if clinic_ids:
        clinics = db.query(Clinic).filter(Clinic.id.in_(clinic_ids)).all()
        clinic_map = {clinic.id: clinic for clinic in clinics}

    clinic_admins = []
    for user in users:
        membership = memberships_by_user.get(user.id)
        linked_clinic = clinic_map.get(membership.clinic_id) if membership else None
        clinic_admins.append(
            ClinicAdminResponse(
                id=user.id,
                full_name=user.full_name,
                phone=user.phone,
                clinic_id=membership.clinic_id if membership else 0,
                clinic_name=linked_clinic.name if linked_clinic else None,
                is_active=user.is_active,
                created_at=user.created_at,
            )
        )

    total_pages = ((total - 1) // safe_limit + 1) if total > 0 else 0
    return ClinicAdminListResponse(
        clinic_admins=clinic_admins,
        total=total,
        page=safe_page,
        limit=safe_limit,
        total_pages=total_pages,
    )


def _resolve_clinic_admin_membership(
    db: Session, user_id: int, clinic_id: Optional[int] = None
) -> Optional[DoctorClinicMembership]:
    query = db.query(DoctorClinicMembership).filter(
        DoctorClinicMembership.doctor_user_id == user_id
    )
    if clinic_id is not None:
        query = query.filter(DoctorClinicMembership.clinic_id == clinic_id)
    return query.order_by(
        DoctorClinicMembership.is_primary_membership.desc(),
        DoctorClinicMembership.joined_at.desc(),
        DoctorClinicMembership.id.desc(),
    ).first()


def _build_clinic_admin_response(
    db: Session, user: User, clinic_id: Optional[int] = None
) -> ClinicAdminResponse:
    membership = _resolve_clinic_admin_membership(db, user.id, clinic_id=clinic_id)
    linked_clinic = None
    if membership is not None:
        linked_clinic = db.query(Clinic).filter(Clinic.id == membership.clinic_id).first()
    return ClinicAdminResponse(
        id=user.id,
        full_name=user.full_name,
        phone=user.phone,
        clinic_id=membership.clinic_id if membership else 0,
        clinic_name=linked_clinic.name if linked_clinic else None,
        is_active=user.is_active,
        created_at=user.created_at,
    )


@router.get("/clinic-admins/{user_id}", response_model=ClinicAdminResponse)
def get_clinic_admin_detail(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin()),
):
    """Get a single clinic admin detail."""
    user = db.query(User).filter(User.id == user_id, User.role == "clinic_admin").first()
    if not user:
        raise AppException.not_found(MessageKey.CLINIC_ADMIN_NOT_FOUND)
    return _build_clinic_admin_response(db, user)


@router.patch("/clinic-admins/{user_id}", response_model=ClinicAdminResponse)
def update_clinic_admin(
    user_id: int,
    payload: UpdateClinicAdminRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin()),
):
    """Update clinic admin fields and optionally switch primary clinic membership."""
    user = db.query(User).filter(User.id == user_id, User.role == "clinic_admin").first()
    if not user:
        raise AppException.not_found(MessageKey.CLINIC_ADMIN_NOT_FOUND)

    if payload.full_name is not None:
        user.full_name = payload.full_name.strip() or None
    if payload.phone is not None:
        normalized_phone = _normalize_uz_phone(payload.phone)
        phone_hash = hash_field(normalized_phone)
        existing = db.query(User).filter(User.phone_hash == phone_hash, User.id != user.id).first()
        if existing:
            raise AppException.conflict(MessageKey.PHONE_ALREADY_REGISTERED)
        user.phone = normalized_phone
        user.phone_hash = phone_hash
    if payload.is_active is not None:
        user.is_active = payload.is_active

    if payload.clinic_id is not None:
        clinic = db.query(Clinic).filter(Clinic.id == payload.clinic_id).first()
        if not clinic:
            raise AppException.not_found(MessageKey.CLINIC_NOT_FOUND)

        existing_membership = _resolve_clinic_admin_membership(
            db, user.id, clinic_id=payload.clinic_id
        )
        if existing_membership:
            existing_membership.status = "active"
            existing_membership.left_at = None
            existing_membership.is_primary_membership = True
        else:
            db.add(
                DoctorClinicMembership(
                    doctor_user_id=user.id,
                    clinic_id=payload.clinic_id,
                    status="active",
                    title="Clinic Administrator",
                    employment_type="employee",
                    is_primary_membership=True,
                )
            )

        # A clinic_admin administers EXACTLY ONE clinic. Deactivate any other
        # active membership (not just demote is_primary) so the membership gate
        # in require_clinic_admin can only ever resolve to this single clinic —
        # otherwise a clinic_admin reassigned to a new clinic would retain
        # access to the old one (cross-clinic). Doctors are unaffected: this
        # endpoint operates only on role='clinic_admin' users.
        db.query(DoctorClinicMembership).filter(
            DoctorClinicMembership.doctor_user_id == user.id,
            DoctorClinicMembership.clinic_id != payload.clinic_id,
            DoctorClinicMembership.status == "active",
        ).update(
            {
                "status": "left",
                "left_at": datetime.now(timezone.utc),
                "is_primary_membership": False,
            },
            synchronize_session=False,
        )

    db.commit()
    db.refresh(user)
    record_admin_action(
        db,
        actor=_,
        action="update",
        resource_type="clinic_admin",
        resource_id=user_id,
    )
    return _build_clinic_admin_response(db, user, clinic_id=payload.clinic_id)


@router.post(
    "/clinic-admins", response_model=ClinicAdminCreatedResponse, status_code=status.HTTP_201_CREATED
)
def create_clinic_admin(
    payload: CreateClinicAdminRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
):
    """Create a new clinic admin user."""
    # Validate clinic exists
    clinic = db.query(Clinic).filter(Clinic.id == payload.clinic_id).first()
    if not clinic:
        raise AppException.not_found(MessageKey.CLINIC_NOT_FOUND)

    # Normalize phone
    normalized_phone = _normalize_uz_phone(payload.phone)

    # Check for existing user
    phone_hash = hash_field(normalized_phone)
    existing = db.query(User).filter(User.phone_hash == phone_hash).first()
    if existing:
        raise AppException.conflict(MessageKey.PHONE_ALREADY_REGISTERED)

    pending_registration = None
    try:
        pending_registration = (
            db.query(PendingRegistration)
            .filter(
                PendingRegistration.phone_hash == hash_field(normalized_phone),
                PendingRegistration.is_verified.is_(False),
            )
            .first()
        )
    except OperationalError:
        # Some sqlite tests do not include this table in their lightweight setup.
        pending_registration = None
    if pending_registration:
        raise AppException.conflict(MessageKey.PHONE_HAS_PENDING_REGISTRATION)

    # Create user with clinic_admin role — password set via setup link SMS
    user = User(
        phone=normalized_phone,
        hashed_password="!PENDING_REGISTRATION",
        role="clinic_admin",
        full_name=payload.full_name,
        is_active=True,
        phone_verified=False,
    )
    db.add(user)
    db.flush()
    temporary_password, password_expires_at = issue_temporary_password(user)

    membership = DoctorClinicMembership(
        doctor_user_id=user.id,
        clinic_id=payload.clinic_id,
        status="active",
        title="Clinic Administrator",
        employment_type="employee",
        is_primary_membership=True,
        invited_by_user_id=get_user_id_as_int(current_user),
    )
    db.add(membership)

    setup_token = PasswordSetupToken.create_for_user(user.id)
    db.add(setup_token)
    db.flush()
    setup_url = f"{settings.APP_BASE_URL}/sp/{setup_token.token}"
    enqueue_sms(
        db,
        phone=normalized_phone,
        template_name="account_setup_link",
        template_params={"url": setup_url},
        dedupe_key=f"account_setup:{user.id}:{setup_token.token}",
    )

    db.commit()
    db.refresh(user)

    record_admin_action(
        db,
        actor=current_user,
        action="create",
        resource_type="clinic_admin",
        resource_id=user.id,
    )
    return ClinicAdminCreatedResponse(
        id=user.id,
        full_name=user.full_name,
        phone=user.phone,
        clinic_id=payload.clinic_id,
        clinic_name=clinic.name,
        is_active=user.is_active,
        created_at=user.created_at,
        sms_dispatched=True,
        login=normalized_phone,
        temporary_password=temporary_password,
        password_expires_at=password_expires_at,
    )


@router.delete("/clinic-admins/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_clinic_admin(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin()),
):
    """Deactivate a clinic admin (soft delete)."""
    user = db.query(User).filter(User.id == user_id, User.role == "clinic_admin").first()
    if not user:
        raise AppException.not_found(MessageKey.CLINIC_ADMIN_NOT_FOUND)

    user.is_active = False
    memberships = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == user.id,
            DoctorClinicMembership.status == "active",
        )
        .all()
    )
    for membership in memberships:
        membership.status = "suspended"
        membership.left_at = datetime.now(timezone.utc)
    db.commit()
    record_admin_action(
        db,
        actor=_,
        action="delete",
        resource_type="clinic_admin",
        resource_id=user_id,
    )
    return None


@router.post("/clinic-admins/{user_id}/reset-password", response_model=TemporaryCredentialsResponse)
def reset_clinic_admin_password(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
):
    user = db.query(User).filter(User.id == user_id, User.role == "clinic_admin").first()
    if not user:
        raise AppException.not_found(MessageKey.CLINIC_ADMIN_NOT_FOUND)
    password, expires_at = issue_temporary_password(user)
    revoke_all_sessions(db, user)
    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="reset_password",
        resource_type="clinic_admin",
        resource_id=user_id,
    )
    return TemporaryCredentialsResponse(
        login=user.phone, temporary_password=password, password_expires_at=expires_at
    )


@router.post("/doctors/verify", response_model=DoctorVerificationResponse)
def verify_doctor(
    request: DoctorVerificationRequest,
    current_user: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    admin_id = get_user_id_as_int(current_user)
    doctor = db.query(Doctor).filter(Doctor.user_id == request.doctor_user_id).first()
    if not doctor:
        raise AppException.not_found(MessageKey.DOCTOR_NOT_FOUND)

    if request.approve:
        doctor.is_verified = True
        doctor.verified_at = datetime.now(timezone.utc)
        doctor.verified_by_user_id = admin_id
        doctor.license_number = request.license_number.strip()
        doctor.license_expires_at = request.license_expires_at
        confirm_declared_specialty(db, doctor, actor_user_id=admin_id)
        response_status = "approved"
    else:
        doctor.is_verified = False
        doctor.verified_at = None
        doctor.verified_by_user_id = None
        response_status = "rejected"

    doctor.verification_note = request.note

    db.commit()
    db.refresh(doctor)

    record_admin_action(
        db,
        actor=current_user,
        action="verify",
        resource_type="doctor",
        resource_id=doctor.user_id,
        detail=f"doctor verification {response_status}",
    )
    return DoctorVerificationResponse(
        status=response_status,
        doctor_user_id=doctor.user_id,
        is_verified=doctor.is_verified,
        verified_at=doctor.verified_at,
        verified_by=doctor.verified_by_user_id,
        license_number=getattr(doctor, "license_number", None),
        license_expires_at=getattr(doctor, "license_expires_at", None),
    )


@router.get("/users", response_model=List[UserListResponse])
def list_all_users(
    role: Optional[str] = None,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    query = db.query(User).filter(User.is_active.is_(True))
    if role:
        query = query.filter(User.role == role)

    users = query.order_by(User.created_at.desc()).all()
    doctor_ids = [user.id for user in users if user.role == "doctor"]
    doctors_by_user_id = {}
    if doctor_ids:
        doctor_rows = (
            db.query(Doctor.user_id, Doctor.is_verified)
            .filter(Doctor.user_id.in_(doctor_ids))
            .all()
        )
        doctors_by_user_id = {user_id: is_verified for user_id, is_verified in doctor_rows}

    return [
        UserListResponse(
            id=user.id,
            phone=user.phone,
            role=user.role,
            full_name=user.full_name,
            created_at=user.created_at,
            is_verified=doctors_by_user_id.get(user.id) if user.role == "doctor" else None,
        )
        for user in users
    ]


@router.get("/patients", response_model=AdminPatientListResponse)
def list_admin_patients(
    clinic_id: Optional[int] = None,
    status_filter: Optional[Literal["active", "paused", "discharged"]] = Query(
        default=None, alias="status"
    ),
    include_inactive: bool = False,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    """List patients with optional clinic + enrollment_status filters.

    Two bugs previously lived here:
      - ``total`` was returning the page size (``len(payload)``) rather
        than the full row count, so the admin UI saw every page report
        the same "total" regardless of position.
      - ``include_inactive=False`` silently overrode an explicit
        ``status`` filter. Requesting ``status=discharged`` returned
        zero rows because the second branch forced ``active`` again.
    """
    query = db.query(Patient, User).outerjoin(User, User.id == Patient.user_id)
    if clinic_id is not None:
        query = query.filter(Patient.clinic_id == clinic_id)
    if status_filter is not None:
        # Explicit status wins. include_inactive is only consulted when
        # the caller didn't say which bucket they want.
        query = query.filter(Patient.enrollment_status == status_filter)
    elif not include_inactive:
        query = query.filter(Patient.enrollment_status == "active")

    total = query.count()
    safe_offset = (page - 1) * limit
    rows = query.order_by(Patient.created_at.desc()).offset(safe_offset).limit(limit).all()
    payload = [_build_admin_patient_item(patient, user) for patient, user in rows]
    return AdminPatientListResponse(total=total, patients=payload)


@router.get("/patients/{patient_id}", response_model=AdminPatientItemResponse)
def get_admin_patient_detail(
    patient_id: int,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    row = (
        db.query(Patient, User)
        .outerjoin(User, User.id == Patient.user_id)
        .filter(Patient.id == patient_id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Patient not found")
    patient, user = row
    return _build_admin_patient_item(patient, user)


@router.post(
    "/patients", response_model=AdminPatientItemResponse, status_code=status.HTTP_201_CREATED
)
def create_admin_patient(
    payload: AdminPatientCreateRequest,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    clinic = db.query(Clinic).filter(Clinic.id == payload.clinic_id).first()
    if not clinic:
        raise HTTPException(status_code=404, detail="Clinic not found")

    normalized_phone = _normalize_uz_phone(payload.phone)
    phone_hash = hash_field(normalized_phone)
    existing_user = db.query(User).filter(User.phone_hash == phone_hash).first()
    if existing_user:
        raise HTTPException(status_code=409, detail="Phone already registered")

    pending_registration = None
    try:
        pending_registration = (
            db.query(PendingRegistration)
            .filter(
                PendingRegistration.phone_hash == hash_field(normalized_phone),
                PendingRegistration.is_verified.is_(False),
            )
            .first()
        )
    except OperationalError:
        pending_registration = None
    if pending_registration:
        raise HTTPException(status_code=409, detail="Phone has pending registration")

    user = User(
        phone=normalized_phone,
        hashed_password="!PENDING_REGISTRATION",
        role="patient",
        full_name=payload.full_name.strip() or None,
        is_active=True,
        phone_verified=False,
    )
    db.add(user)
    db.flush()

    patient = Patient(
        user_id=user.id,
        clinic_id=payload.clinic_id,
        enrollment_status="active",
    )
    db.add(patient)
    db.flush()

    setup_token = PasswordSetupToken.create_for_user(user.id)
    db.add(setup_token)
    db.flush()
    setup_url = f"{settings.APP_BASE_URL}/sp/{setup_token.token}"
    enqueue_sms(
        db,
        phone=normalized_phone,
        template_name="account_setup_link",
        template_params={"url": setup_url},
        dedupe_key=f"account_setup:{user.id}:{setup_token.token}",
    )

    db.commit()
    db.refresh(patient)
    db.refresh(user)
    item = _build_admin_patient_item(patient, user)
    item.sms_dispatched = True
    record_admin_action(
        db,
        actor=_,
        action="create",
        resource_type="patient",
        resource_id=patient.id,
    )
    return item


@router.patch("/patients/{patient_id}", response_model=AdminPatientItemResponse)
def update_admin_patient(
    patient_id: int,
    payload: AdminPatientUpdateRequest,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    user = db.query(User).filter(User.id == patient.user_id).first() if patient.user_id else None

    if payload.clinic_id is not None:
        clinic = db.query(Clinic).filter(Clinic.id == payload.clinic_id).first()
        if not clinic:
            raise HTTPException(status_code=404, detail="Clinic not found")
        patient.clinic_id = payload.clinic_id

    if payload.full_name is not None:
        cleaned_name = payload.full_name.strip() or None
        if user is not None:
            user.full_name = cleaned_name

    if payload.phone is not None:
        normalized_phone = _normalize_uz_phone(payload.phone)
        phone_hash = hash_field(normalized_phone)
        existing_user = (
            db.query(User).filter(User.phone_hash == phone_hash, User.id != patient.user_id).first()
        )
        if existing_user:
            raise HTTPException(status_code=409, detail="Phone already registered")
        if user is not None:
            user.phone = normalized_phone

    if payload.enrollment_status is not None:
        patient.enrollment_status = payload.enrollment_status
        if payload.enrollment_status == "discharged":
            patient.discharged_at = datetime.now(timezone.utc)
        elif payload.enrollment_status == "active":
            patient.discharged_at = None

    if payload.is_active is not None and user is not None:
        user.is_active = payload.is_active

    db.commit()
    db.refresh(patient)
    if user is not None:
        db.refresh(user)
    record_admin_action(
        db,
        actor=_,
        action="update",
        resource_type="patient",
        resource_id=patient_id,
    )
    return _build_admin_patient_item(patient, user)


@router.delete("/patients/{patient_id}")
def delete_admin_patient(
    patient_id: int,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    """Soft-delete patient enrollment and deactivate linked user for monitoring-safe retention."""
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    patient.enrollment_status = "discharged"
    patient.discharged_at = datetime.now(timezone.utc)

    if patient.user_id is not None:
        user = db.query(User).filter(User.id == patient.user_id).first()
        if user is not None:
            user.is_active = False

    db.commit()
    record_admin_action(
        db,
        actor=_,
        action="delete",
        resource_type="patient",
        resource_id=patient_id,
    )
    return {"status": "deleted", "patient_id": patient.id, "soft_deleted": True}


def _build_admin_doctor_detail(
    db: Session, user: User, doctor: Optional[Doctor]
) -> AdminDoctorDetailResponse:
    window_start = datetime.now(timezone.utc) - timedelta(days=30)
    in_progress_statuses = (
        PlanStatus.DRAFT.value,
        PlanStatus.VALIDATED.value,
        PlanStatus.APPROVED.value,
        PlanStatus.DELIVERED.value,
        PlanStatus.PAUSED.value,
    )
    memberships = (
        db.query(DoctorClinicMembership, Clinic)
        .join(Clinic, Clinic.id == DoctorClinicMembership.clinic_id)
        .filter(DoctorClinicMembership.doctor_user_id == user.id)
        .order_by(DoctorClinicMembership.status.desc(), DoctorClinicMembership.joined_at.desc())
        .all()
    )
    active_patients = (
        db.query(func.count(func.distinct(DoctorPatient.patient_id)))
        .filter(
            active_assignment_filter(doctor_id=user.id),
        )
        .scalar()
        or 0
    )
    active_plans = (
        db.query(func.count(RehabPlan.id))
        .filter(
            RehabPlan.doctor_id == user.id,
            RehabPlan.status == PlanStatus.ACTIVE.value,
        )
        .scalar()
        or 0
    )
    completed_plans = (
        db.query(func.count(RehabPlan.id))
        .filter(
            RehabPlan.doctor_id == user.id,
            RehabPlan.status == PlanStatus.COMPLETED.value,
        )
        .scalar()
        or 0
    )
    in_progress_plans = (
        db.query(func.count(RehabPlan.id))
        .filter(
            RehabPlan.doctor_id == user.id,
            RehabPlan.status.in_(in_progress_statuses),
        )
        .scalar()
        or 0
    )
    rejected_plans = (
        db.query(func.count(RehabPlan.id))
        .filter(
            RehabPlan.doctor_id == user.id,
            RehabPlan.status == PlanStatus.REJECTED.value,
        )
        .scalar()
        or 0
    )
    total_patients_assigned = (
        db.query(func.count(func.distinct(DoctorPatient.patient_id)))
        .filter(DoctorPatient.doctor_id == user.id)
        .scalar()
        or 0
    )
    paused_patients = (
        db.query(func.count(func.distinct(DoctorPatient.patient_id)))
        .filter(
            DoctorPatient.doctor_id == user.id,
            DoctorPatient.status == "paused",
        )
        .scalar()
        or 0
    )
    ended_patient_episodes = (
        db.query(func.count(func.distinct(DoctorPatient.patient_id)))
        .filter(
            DoctorPatient.doctor_id == user.id,
            DoctorPatient.status.in_(("completed", "transferred", "inactive")),
        )
        .scalar()
        or 0
    )
    discharged_patients = (
        db.query(func.count(func.distinct(Patient.id)))
        .join(DoctorPatient, DoctorPatient.patient_id == Patient.id)
        .filter(
            DoctorPatient.doctor_id == user.id,
            Patient.enrollment_status == "discharged",
        )
        .scalar()
        or 0
    )
    approved_plans_last_30_days = (
        db.query(func.count(RehabPlan.id))
        .filter(
            RehabPlan.doctor_id == user.id,
            RehabPlan.approved_at.is_not(None),
            RehabPlan.approved_at >= window_start,
        )
        .scalar()
        or 0
    )
    completed_tasks_last_30_days = (
        db.query(func.count(func.distinct(DailyTask.id)))
        .join(DoctorPatient, DoctorPatient.patient_id == DailyTask.patient_id)
        .filter(
            DoctorPatient.doctor_id == user.id,
            DailyTask.status == "completed",
            DailyTask.scheduled_date >= window_start.date(),
        )
        .scalar()
        or 0
    )

    return AdminDoctorDetailResponse(
        doctor_user_id=user.id,
        doctor_profile_id=getattr(doctor, "id", None),
        full_name=user.full_name,
        phone=user.phone,
        is_active=bool(user.is_active),
        specialty=public_specialty(getattr(doctor, "specialty", None)),
        specialty_status=getattr(doctor, "specialty_status", None),
        pending_specialty_change=pending_change_payload(
            pending_specialty_change(db, doctor) if doctor is not None else None
        ),
        bio=getattr(doctor, "bio", None),
        experience_years=getattr(doctor, "experience_years", None),
        portfolio_summary=getattr(doctor, "portfolio_summary", None),
        public_slug=getattr(doctor, "public_slug", None),
        is_verified=bool(getattr(doctor, "is_verified", False)),
        verified_at=getattr(doctor, "verified_at", None),
        verified_by_user_id=getattr(doctor, "verified_by_user_id", None),
        is_public_profile=bool(getattr(doctor, "is_public_profile", True)),
        review_count=int(getattr(doctor, "review_count", 0) or 0),
        rating_avg=getattr(doctor, "rating_avg", None),
        active_patients=int(active_patients),
        active_plans=int(active_plans),
        completed_plans=int(completed_plans),
        in_progress_plans=int(in_progress_plans),
        rejected_plans=int(rejected_plans),
        total_patients_assigned=int(total_patients_assigned),
        paused_patients=int(paused_patients),
        ended_patient_episodes=int(ended_patient_episodes),
        discharged_patients=int(discharged_patients),
        approved_plans_last_30_days=int(approved_plans_last_30_days),
        completed_tasks_last_30_days=int(completed_tasks_last_30_days),
        revenue_total_uzs=0.0,
        revenue_monthly_recurring_uzs=0.0,
        revenue_growth_percent=0.0,
        revenue_balance_uzs=0.0,
        revenue_monthly_change_uzs=0.0,
        memberships=[
            {
                "clinic_id": clinic.id,
                "clinic_name": clinic.name,
                "clinic_slug": clinic.slug,
                "status": membership.status,
                "title": membership.title,
                "employment_type": membership.employment_type,
                "is_primary_membership": membership.is_primary_membership,
                "joined_at": membership.joined_at,
                "left_at": membership.left_at,
            }
            for membership, clinic in memberships
        ],
        created_at=getattr(user, "created_at", None),
        updated_at=getattr(user, "updated_at", None),
    )


@router.get("/doctors/{doctor_id}", response_model=AdminDoctorDetailResponse)
def get_admin_doctor_detail(
    doctor_id: int,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")
    user = db.query(User).filter(User.id == doctor.user_id, User.role == "doctor").first()
    if not user:
        raise HTTPException(status_code=404, detail="Doctor user not found")
    return _build_admin_doctor_detail(db, user, doctor)


@router.patch("/doctors/{doctor_id}", response_model=AdminDoctorDetailResponse)
def update_admin_doctor_detail(
    doctor_id: int,
    payload: AdminDoctorUpdateRequest,
    current_user: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")
    user = db.query(User).filter(User.id == doctor.user_id, User.role == "doctor").first()
    if not user:
        raise HTTPException(status_code=404, detail="Doctor user not found")

    if payload.full_name is not None:
        user.full_name = payload.full_name
    if payload.phone is not None:
        normalized = _normalize_uz_phone(payload.phone)
        new_hash = hash_field(normalized)
        existing = db.query(User).filter(User.phone_hash == new_hash, User.id != user.id).first()
        if existing:
            raise HTTPException(status_code=409, detail="Phone already registered")
        user.phone = normalized
        user.phone_hash = new_hash
    if payload.is_active is not None:
        user.is_active = payload.is_active

    if payload.specialty is not None:
        doctor.specialty = payload.specialty
    if payload.bio is not None:
        doctor.bio = payload.bio
    if payload.experience_years is not None:
        doctor.experience_years = payload.experience_years
    if payload.portfolio_summary is not None:
        doctor.portfolio_summary = payload.portfolio_summary
    if payload.public_slug is not None:
        doctor.public_slug = payload.public_slug
    if payload.is_public_profile is not None:
        doctor.is_public_profile = payload.is_public_profile

    if payload.is_verified is not None:
        doctor.is_verified = payload.is_verified
        if payload.is_verified:
            doctor.verified_at = datetime.now(timezone.utc)
            doctor.verified_by_user_id = get_user_id_as_int(current_user)
        else:
            doctor.verified_at = None
            doctor.verified_by_user_id = None

    db.commit()
    db.refresh(user)
    db.refresh(doctor)
    record_admin_action(
        db,
        actor=current_user,
        action="update",
        resource_type="doctor",
        resource_id=doctor_id,
    )
    return _build_admin_doctor_detail(db, user, doctor)


@router.delete("/doctors/{doctor_id}")
def delete_admin_doctor(
    doctor_id: int,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")
    user = db.query(User).filter(User.id == doctor.user_id, User.role == "doctor").first()
    if not user:
        raise HTTPException(status_code=404, detail="Doctor user not found")

    memberships = (
        db.query(DoctorClinicMembership)
        .filter(DoctorClinicMembership.doctor_user_id == user.id)
        .all()
    )

    user.is_active = False
    if doctor:
        doctor.is_public_profile = False
    for membership in memberships:
        membership.status = "suspended"
        membership.left_at = datetime.now(timezone.utc)

    db.commit()
    record_admin_action(
        db,
        actor=_,
        action="delete",
        resource_type="doctor",
        resource_id=doctor_id,
    )
    return {"status": "deleted", "doctor_user_id": user.id, "doctor_profile_id": doctor.id}


def _specialty_response(doctor_user_id: int, doctor: Doctor) -> DoctorSpecialtyResponse:
    return DoctorSpecialtyResponse(
        doctor_user_id=doctor_user_id,
        specialty=public_specialty(doctor.specialty),
        subspecialties=list(doctor.subspecialties or []),
        specialty_status=doctor.specialty_status,
        specialty_version=doctor.specialty_version,
        specialty_confirmed_at=doctor.specialty_confirmed_at,
    )


@router.put("/doctors/{doctor_user_id}/specialty", response_model=DoctorSpecialtyResponse)
def assign_doctor_specialty(
    doctor_user_id: int,
    payload: DoctorSpecialtyAssignRequest,
    current_user: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    """The system admin assigns a doctor's specialty; it lands confirmed (ADD-SPEC-010)."""
    doctor = (
        db.query(Doctor)
        .join(User, User.id == Doctor.user_id)
        .filter(Doctor.user_id == doctor_user_id, User.role == "doctor")
        .first()
    )
    if doctor is None:
        raise AppException.not_found(MessageKey.DOCTOR_NOT_FOUND)
    try:
        assign_specialty(
            db,
            doctor,
            payload.specialty,
            payload.subspecialties,
            actor_user_id=current_user.id,
            reason="assigned_by_system_admin",
        )
    except ValueError as exc:
        field = "subspecialties" if str(exc) == "unsupported_subspecialty" else "specialty"
        raise AppException.unprocessable(
            MessageKey.UNKNOWN_SPECIALTY,
            details=[{"field": field, "allowed": sorted(SPECIALTY_DOMAINS)}],
        ) from exc
    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="set_specialty",
        resource_type="doctor",
        resource_id=doctor_user_id,
    )
    return _specialty_response(doctor_user_id, doctor)


@router.post("/doctors/{doctor_user_id}/specialty/review", response_model=DoctorSpecialtyResponse)
def review_doctor_specialty_change(
    doctor_user_id: int,
    payload: DoctorSpecialtyReviewRequest,
    current_user: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    """The system admin approves or rejects a specialty change a doctor requested."""
    doctor = db.query(Doctor).filter(Doctor.user_id == doctor_user_id).first()
    try:
        if doctor is None:
            raise NoPendingSpecialtyChange()
        resolve_specialty_change(db, doctor, approve=payload.approve, actor_user_id=current_user.id)
    except NoPendingSpecialtyChange:
        raise AppException.not_found(MessageKey.SPECIALTY_REVIEW_NOT_FOUND)
    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="review_specialty",
        resource_type="doctor",
        resource_id=doctor_user_id,
        detail=f"approved={payload.approve} reason={(payload.reason or '')[:120]}",
    )
    return _specialty_response(doctor_user_id, doctor)


@router.get("/users/{user_id}", response_model=AdminUserDetailResponse)
def get_admin_user_detail(
    user_id: int,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    doctor_profile = None
    if user.role == "doctor":
        doctor = db.query(Doctor).filter(Doctor.user_id == user.id).first()
        if doctor:
            doctor_profile = {
                "doctor_profile_id": doctor.id,
                "specialty": public_specialty(doctor.specialty),
                "is_verified": doctor.is_verified,
                "verified_at": doctor.verified_at,
                "is_public_profile": doctor.is_public_profile,
            }

    return AdminUserDetailResponse(
        id=user.id,
        full_name=user.full_name,
        phone=user.phone,
        role=user.role,
        is_active=user.is_active,
        phone_verified=bool(user.phone_verified),
        created_at=user.created_at,
        updated_at=user.updated_at,
        doctor_profile=doctor_profile,
    )


@router.patch("/users/{user_id}", response_model=AdminUserDetailResponse)
def update_admin_user_detail(
    user_id: int,
    payload: AdminUserUpdateRequest,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    deactivating = payload.is_active is False and user.is_active
    removing_admin_role = (
        payload.role is not None and payload.role != "admin" and user.role == "admin"
    )
    if deactivating or removing_admin_role:
        if user.id == _.id:
            raise HTTPException(
                status_code=409, detail="Administrators cannot disable their own account"
            )
        if user.role == "admin":
            # Lock the complete active-admin set in a stable order. Concurrent
            # demotions/deactivations serialize here, so two requests cannot
            # both observe the other administrator and remove the final two.
            active_admins = (
                db.query(User)
                .filter(User.role == "admin", User.is_active.is_(True))
                .order_by(User.id)
                .with_for_update()
                .all()
            )
            if len(active_admins) <= 1:
                raise HTTPException(
                    status_code=409, detail="The final active administrator cannot be disabled"
                )

    if payload.full_name is not None:
        user.full_name = payload.full_name
    if payload.phone is not None:
        normalized = _normalize_uz_phone(payload.phone)
        new_hash = hash_field(normalized)
        existing = db.query(User).filter(User.phone_hash == new_hash, User.id != user.id).first()
        if existing:
            raise HTTPException(status_code=409, detail="Phone already registered")
        user.phone = normalized
        user.phone_hash = new_hash
    if payload.role is not None:
        user.role = payload.role
        if payload.role == "doctor":
            doctor = db.query(Doctor).filter(Doctor.user_id == user.id).first()
            if not doctor:
                db.add(Doctor(user_id=user.id))
    if payload.is_active is not None:
        user.is_active = payload.is_active

    db.commit()
    record_admin_action(
        db,
        actor=_,
        action="update",
        resource_type="user",
        resource_id=user_id,
    )
    return get_admin_user_detail(user_id=user.id, _=None, db=db)


@router.delete("/users/{user_id}")
def delete_admin_user(
    user_id: int,
    _: User = Depends(require_admin()),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == _.id:
        raise HTTPException(
            status_code=409, detail="Administrators cannot disable their own account"
        )
    if user.role == "admin" and user.is_active:
        active_admins = (
            db.query(User)
            .filter(User.role == "admin", User.is_active.is_(True))
            .order_by(User.id)
            .with_for_update()
            .all()
        )
        if len(active_admins) <= 1:
            raise HTTPException(
                status_code=409, detail="The final active administrator cannot be disabled"
            )
    user.is_active = False
    db.commit()
    record_admin_action(
        db,
        actor=_,
        action="delete",
        resource_type="user",
        resource_id=user_id,
        detail="admin deactivated user account",
    )
    return {"status": "deleted", "user_id": user_id}
