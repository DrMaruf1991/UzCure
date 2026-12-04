"""
M-01 FIX: Pydantic response models for API endpoints.
=======================================================
Central response schemas for endpoints that previously returned raw dicts.
Enforces output validation, auto-generates OpenAPI docs, prevents data leaks.

FDA CDS Guidance: Deterministic output contracts for clinical decision support.
"""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field

from app.core.language_utils import STORABLE_LANGUAGE_PATTERN


# ============================================================================
# Common patterns
# ============================================================================
class GenericEndpointResponse(BaseModel):
    """Permissive schema for endpoints that return ad-hoc dicts.

    Use this as a transitional ``response_model`` to satisfy OpenAPI schema
    generation on endpoints that have not yet been migrated to strict Pydantic
    models. It accepts any extra keys; downstream clients get a typed
    ``Record<string, unknown>`` on codegen instead of ``any``.

    Prefer a dedicated ``BaseModel`` when the response shape is stable.
    """

    model_config = ConfigDict(extra="allow")


class StatusResponse(BaseModel):
    """Generic status response."""

    status: str
    message: Optional[str] = None


class AdminMutationResponse(BaseModel):
    """Permissive envelope for admin create/update mutations that return the
    affected resource (id/name/...) alongside a status. Kept separate from
    StatusResponse (which is strict: status required, no extras) so those
    handlers can return the created/updated resource without a 500."""

    status: Optional[str] = None
    model_config = ConfigDict(extra="allow")


class StatusWithIdResponse(BaseModel):
    """Status response with an ID."""

    status: str
    message: Optional[str] = None
    id: Optional[int] = None


# ============================================================================
# Monitoring (monitoring.py)
# ============================================================================
class HealthCheckResponse(BaseModel):
    status: str
    providers_available: int


# ============================================================================
# GDPR (gdpr.py)
# ============================================================================
class GdprDeletionResponse(BaseModel):
    status: str  # "completed", or "incomplete" when a step below did not run
    patient_id: int
    action: str
    message: str
    # Erasure steps that failed, so their rows remain (e.g. "llm_usage_logs").
    incomplete_steps: List[str] = []


class GdprExportResponse(BaseModel):
    # GDPR Art.20 data portability: the response MUST carry the full export
    # payload. `StatusResponse` (requires `status`) was the wrong model.
    export_version: Optional[str] = None
    exported_at: Optional[str] = None
    data_controller: Optional[str] = None
    patient_info: Optional[Dict[str, Any]] = None
    rehabilitation_plans: Optional[List[Dict[str, Any]]] = None
    ai_audit_trail: Optional[List[Dict[str, Any]]] = None
    model_config = ConfigDict(extra="allow")


# ============================================================================
# Evidence Ledger (evidence_ledger_api.py)
# ============================================================================
class LedgerEntry(BaseModel):
    plan_id: str
    generated_at: Optional[str] = None
    is_fully_compliant: Optional[bool] = None
    requires_doctor_review: Optional[bool] = None
    doctor_review_reasons: Optional[Any] = None
    guideline_pack_ids: Optional[Any] = None
    safety_rules_fired: Optional[Any] = None
    exercise_ids_prescribed: Optional[Any] = None
    exercises_removed_by_fortress: Optional[Any] = None
    unresolved_drugs: Optional[Any] = None
    # DB stores this field as Integer; keep response compatible with legacy string consumers.
    overall_evidence_tier: Optional[int | str] = None
    constraint_violations: Optional[Any] = None
    violation_count: Optional[int] = None
    worst_violation_severity: Optional[str] = None


class PatientLedgerResponse(BaseModel):
    patient_id: int
    entries: List[LedgerEntry]
    total: int


class PlanItemEvidenceEntry(BaseModel):
    item_id: str
    exercise_id: Optional[str] = None
    # DB stores evidence tiers as Integer; allow legacy string payloads too.
    evidence_tier: Optional[int | str] = None
    dose_assigned: Optional[Any] = None
    dose_envelope_from_registry: Optional[Any] = None
    fortress_v2_registry: Optional[Any] = None
    fortress_v3_dose: Optional[Any] = None
    fortress_v4_contra: Optional[Any] = None
    fortress_v5_drug: Optional[Any] = None
    fortress_v7_evidence: Optional[Any] = None


class LedgerDetail(BaseModel):
    patient_id: Optional[int] = None
    generated_at: Optional[str] = None
    is_fully_compliant: Optional[bool] = None
    drug_verification: Optional[Any] = None
    fortress_results: Optional[Any] = None
    guideline_pack_ids: Optional[Any] = None
    plan_hash: Optional[str] = None
    # Stored as Integer in DB, but some clients still consume string values.
    signing_key_version: Optional[int | str] = None


class PlanEvidenceResponse(BaseModel):
    plan_id: str
    ledger: LedgerDetail
    items: List[PlanItemEvidenceEntry]


class LineageEntry(BaseModel):
    sequence: Optional[int] = None
    plan_id: str
    reason: Optional[str] = None
    phase: Optional[str] = None
    previous_plan_id: Optional[str] = None
    improvements: Optional[Any] = None
    drug_changes: Optional[Any] = None
    created_at: Optional[str] = None


class PlanLineageResponse(BaseModel):
    patient_id: int
    lineage: List[LineageEntry]


class SignoffResponse(BaseModel):
    signoff_id: int
    action: str
    plan_id: str


class PendingReviewsResponse(BaseModel):
    pending: List[Any]


# ============================================================================
# AUTHENTICATION RESPONSES (auth.py)
# ============================================================================
class OtpSentResponse(BaseModel):
    """Response after sending OTP"""

    status: str = "sent"
    message: str
    method: str
    expires_in: int = 300
    otp_code: Optional[str] = None


class PasswordResetVerifiedResponse(BaseModel):
    """One-time proof returned after a password-reset OTP is verified."""

    status: str = "verified"
    reset_token: str
    expires_in: int


class RegisterInitResponse(BaseModel):
    """Response after initiating registration (step 1)"""

    status: str = "otp_sent"
    registration_id: str
    expires_in: int
    message: str
    otp_code: Optional[str] = None


class RegisterResponse(BaseModel):
    """Response after completing registration (step 2)"""

    status: str
    user_id: int
    role: str
    message: str
    phone_verified: bool = True


class AuthMeResponse(BaseModel):
    id: int
    role: str
    full_name: Optional[str] = None
    phone: Optional[str] = None
    phone_verified: bool = False
    onboarding_completed: bool = False
    current_clinic_id: Optional[int] = None
    current_clinic_slug: Optional[str] = None
    current_clinic_name: Optional[str] = None
    has_clinic_access: bool = False
    # Doctor gating (Phase: composer unlock). Present only for doctor role; the
    # frontend gates clinical features on (is_doctor_verified AND membership active).
    is_doctor_verified: Optional[bool] = None
    membership_status: Optional[str] = None


class AuthSessionContextResponse(BaseModel):
    """Minimal server-readable identity context; contains no profile or PHI fields."""

    authenticated: bool = True
    user_id: int
    role: str
    current_clinic_id: Optional[int] = None
    current_clinic_slug: Optional[str] = None
    workspace_context_available: bool = False
    workspace_read_only: bool = False
    # Set only for sessions opened via /auth/workspace-access, i.e. the public
    # "explore a workspace" path that takes no credentials.
    workspace_session: bool = False
    # A doctor who has not chosen a specialty: the client shows the selection step before
    # any workspace, and the API answers 428 SPECIALTY_REQUIRED until one is chosen.
    specialty_required: bool = False
    # Signed double-submit token for a fresh cross-origin SPA tab. The endpoint
    # is authenticated and private/no-store; this contains no profile or PHI.
    csrf_token: str
    preferred_language: str
    access_expires_at: datetime


class AuthMeUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    # Generated from STORABLE_LANGUAGE_CODES, not hand-written: a literal
    # `^(en|ru|uz)$` here rejected `uz-cyrl`, which the rest of the stack has
    # supported end to end since notification_templates gained transliteration.
    # This was the fourth copy of that regex; language_utils documents the three
    # in app/schemas/patient.py that made Uzbek-Cyrillic patients unrecordable.
    preferred_language: Optional[str] = Field(default=None, pattern=STORABLE_LANGUAGE_PATTERN)


class AuthSessionItemResponse(BaseModel):
    id: int
    is_active: bool
    is_current: bool = False
    device_info: Optional[str] = None
    ip_address: Optional[str] = None
    created_at: Optional[str] = None
    last_seen_at: Optional[str] = None
    expires_at: Optional[str] = None
    revoked_at: Optional[str] = None


class AuthSessionsResponse(BaseModel):
    sessions: List[AuthSessionItemResponse]


# ============================================================================
# Exercise Registry (exercise_registry.py)
# ============================================================================
class RegistryStatsResponse(BaseModel):
    total_exercises: int
    total_videos: int
    videos_planned: int
    video_host_configured: bool
    registries: Dict[str, Any]
    version: str
    # Retained for older clients of the historical registry-stats contract.
    specialties: Optional[int] = None
    video_coverage: Optional[str] = None
    db_backed: Optional[bool] = None


class ExerciseListResponse(BaseModel):
    exercises: List[Dict[str, Any]]
    total: int


class ExerciseDetailResponse(BaseModel):
    # The handler's real payload. Before 2026-09-17 this model required fields the
    # handler never returned, so every successful call answered 500 after the work
    # was done (tests/unit/test_handler_returns_satisfy_response_model.py).
    exercise_id: str
    exercise: Dict[str, Any]
    registry: str
    has_video: bool


class ExerciseSearchResponse(BaseModel):
    # The handler's real payload. Before 2026-09-17 this model required fields the
    # handler never returned, so every successful call answered 500 after the work
    # was done (tests/unit/test_handler_returns_satisfy_response_model.py).
    results: List[Dict[str, Any]]
    query: Optional[str] = None
    count: int
    total_matches: int


class ExerciseIdListResponse(BaseModel):
    ids: Optional[List[str]] = None
    exercise_ids: Optional[List[str]] = None
    total: int


# ============================================================================
# Notifications (notifications.py) - M-01 Batch 2
# ============================================================================
class NotificationItem(BaseModel):
    id: Optional[int] = None
    title: Optional[str] = None
    message: Optional[str] = None
    type: Optional[str] = None
    is_read: Optional[bool] = None
    created_at: Optional[str] = None


class NotificationListResponse(BaseModel):
    notifications: List[NotificationItem]
    total: int


class UnreadCountResponse(BaseModel):
    unread_count: int


class MarkReadResponse(BaseModel):
    status: str
    notification_id: int


# ============================================================================
# Alerts (alerts.py) - M-01 Batch 2
# ============================================================================
class AlertActionResponse(BaseModel):
    status: str
    alert_id: int
    action: Optional[str] = None


# ============================================================================
# Messages (messages.py) - M-01 Batch 2
# ============================================================================
class MessageSentResponse(BaseModel):
    status: str
    message_id: Optional[int] = None


# ============================================================================
# Decision Transparency (decision_transparency_api.py) - M-01 Batch 2
# ============================================================================
# plan_id here is rehab_plans.id (an INTEGER PK), and each handler returns a flat
# payload (exercise_definition/evidence/dosage/safety/guidelines keys), not a
# single nested field. Type plan_id as int and allow the full payload through.
class ExerciseExplanationResponse(BaseModel):
    plan_id: int
    exercise_id: str
    model_config = ConfigDict(extra="allow")


class DosageExplanationResponse(BaseModel):
    plan_id: int
    exercise_id: str
    model_config = ConfigDict(extra="allow")


class SafetyExplanationResponse(BaseModel):
    plan_id: int
    model_config = ConfigDict(extra="allow")


class GuidelineExplanationResponse(BaseModel):
    plan_id: int
    model_config = ConfigDict(extra="allow")


# ============================================================================
# Gamification (gamification.py) - M-01 Batch 2
# ============================================================================
class GamificationStatsResponse(BaseModel):
    patient_id: Optional[int] = None
    total_points: Optional[int] = None
    level: Optional[int] = None
    streak: Optional[int] = None


class BadgeListResponse(BaseModel):
    earned: List[Dict[str, Any]]
    available: List[Dict[str, Any]]


class LeaderboardResponse(BaseModel):
    leaderboard: List[Dict[str, Any]]


class AwardPointsResponse(BaseModel):
    status: str
    points_awarded: Optional[int] = None
    new_total: Optional[int] = None


# ============================================================================
# FHIR (fhir.py) - M-01 Batch 2
# ============================================================================
class FhirResourceResponse(BaseModel):
    """Generic FHIR response - flexible dict structure per FHIR R4 spec."""

    resourceType: str
    id: Optional[str] = None

    model_config = ConfigDict(extra="allow")


class FhirBundleResponse(BaseModel):
    resourceType: str = "Bundle"
    type: str = "searchset"
    total: Optional[int] = None
    entry: Optional[List[Dict[str, Any]]] = None

    model_config = ConfigDict(extra="allow")


# ============================================================================
# Patient Progress (patient_progress.py) - M-01 Batch 3
# ============================================================================
class ProgressStatsResponse(BaseModel):
    # The /stats handler returns {status, stats:{...}}; these must survive
    # serialization (they were dropped when only the flat fields were declared).
    status: Optional[str] = None
    stats: Optional[Dict[str, Any]] = None
    total_days: Optional[int] = None
    completed_days: Optional[int] = None
    missed_days: Optional[int] = None
    streak: Optional[int] = None
    compliance_rate: Optional[float] = None


class DayCompleteResponse(BaseModel):
    status: str
    date: Optional[str] = None
    message: Optional[str] = None
    # complete_day and miss_day both report the streak they just changed, and
    # the patient's app could not read any of it back.
    current_day: Optional[int] = None
    current_streak: Optional[int] = None
    total_days_completed: Optional[int] = None
    total_days_missed: Optional[int] = None


# ============================================================================
# Outcomes (outcomes.py) - M-01 Batch 3
# ============================================================================
class OutcomeSummaryResponse(BaseModel):
    patient_id: Optional[int] = None
    assessments: Optional[Dict[str, Any]] = None
    summary: Optional[Dict[str, Any]] = None
    compliance: Optional[Dict[str, Any]] = None
    trends: Optional[Dict[str, Any]] = None
    # The /patient/{id}/summary handler returns a flat `compliance_rate`; this
    # model has no extra="allow", so without this line the doctor's adherence
    # number was dropped in serialisation and the response reported it nowhere.
    # Same defect as DailyLogStatsResponse above, which was fixed and not swept.
    compliance_rate: Optional[float] = None


class ChartDataResponse(BaseModel):
    patient_id: Optional[int] = None
    chart_data: Optional[List[Dict[str, Any]]] = None
    # The /my/chart-data handler returns {metric, unit, data:[...]}; declare them so
    # the real series is not stripped out of the response.
    metric: Optional[str] = None
    unit: Optional[str] = None
    # The no-data branch returns {"error": ...}; undeclared, it was dropped, so a
    # failure was served as an empty chart rather than as a failure.
    error: Optional[str] = None
    data: Optional[List[Dict[str, Any]]] = None


class ComplianceResponse(BaseModel):
    patient_id: Optional[int] = None
    compliance: Optional[Dict[str, Any]] = None
    # The /my/compliance handler returns {logs, summary} and neither was declared,
    # so the endpoint served {"patient_id": null, "compliance": null} -- a 200 that
    # answered nothing -- for every patient who asked.
    logs: Optional[List[Dict[str, Any]]] = None
    summary: Optional[Dict[str, Any]] = None


# ============================================================================
# Sync (sync.py) - M-01 Batch 3
# ============================================================================
class SyncStatusResponse(BaseModel):
    # Handler returns {current_version, total_changes_tracked, offline_enabled, ...};
    # `status` was required but never emitted.
    status: Optional[str] = None
    last_sync: Optional[str] = None
    pending_changes: Optional[int] = None
    model_config = ConfigDict(extra="allow")


# ============================================================================
# Triage (triage.py) - M-01 Batch 3
# ============================================================================
class TriageResultResponse(BaseModel):
    status: str
    triage_level: Optional[str] = None
    recommendations: Optional[List[str]] = None
    # Both triage handlers return patient_id and message; neither was declared.
    patient_id: Optional[int] = None
    message: Optional[str] = None


class TriageStatusResponse(BaseModel):
    status: str
    active: Optional[bool] = None
    patient_id: Optional[int] = None
    message: Optional[str] = None


# ============================================================================
# Scheduler (scheduler.py) - M-01 Batch 3
# ============================================================================
class TaskGenerationResponse(BaseModel):
    status: str
    tasks_generated: Optional[int] = None
    message: Optional[str] = None
    # Both the API and the cron entry point return the generator's own result --
    # how many tasks for how many patients, and any per-patient failures -- and
    # neither could report it. The cron job is unattended, which is exactly where
    # a dropped result matters most.
    details: Optional[Dict[str, Any]] = None
    result: Optional[Dict[str, Any]] = None


# ============================================================================
# Service Hub (service_hub.py) - M-01 Batch 4
# ============================================================================
class DoctorAnalyticsResponse(BaseModel):
    doctor_id: Optional[int] = None
    analytics: Optional[Dict[str, Any]] = None
    model_config = ConfigDict(
        extra="allow"
    )  # Q2-FIX-DOCTOR: accept flat stats from analytics_service


class PatientProgressAnalyticsResponse(BaseModel):
    patient_id: Optional[int] = None
    progress: Optional[Dict[str, Any]] = None
    model_config = ConfigDict(
        extra="allow"
    )  # Q2-FIX-PATIENT: accept flat stats from analytics_service


class PopulationStatsResponse(BaseModel):
    total_patients: Optional[int] = None
    stats: Optional[Dict[str, Any]] = None
    model_config = ConfigDict(extra="allow")  # Q2-FIX-POP: accept flat stats from analytics_service


class RiskPatientsResponse(BaseModel):
    patients: Optional[List[Dict[str, Any]]] = None
    total: Optional[int] = None


class PubmedSearchResponse(BaseModel):
    query: Optional[str] = None
    results: Optional[List[Dict[str, Any]]] = None
    total: Optional[int] = None
    # This model and its handler were never the same shape: the handler searches
    # on condition + intervention and reports result_count, and declared none of
    # them, while `query` and `total` above are declared and never returned.
    condition: Optional[str] = None
    intervention: Optional[str] = None
    result_count: Optional[int] = None


class EvidenceLevelResponse(BaseModel):
    level: Optional[str] = None
    description: Optional[str] = None
    # The grade A/B/C was served without the counts it was derived from, so a
    # caller could read the conclusion and not the evidence behind it.
    confidence: Optional[str] = None
    sr_count: Optional[int] = None
    rct_count: Optional[int] = None
    total_results: Optional[int] = None


class PlanValidationResponse(BaseModel):
    plan_id: Optional[str] = None
    valid: Optional[bool] = None
    issues: Optional[List[Dict[str, Any]]] = None


class PainTrendResponse(BaseModel):
    # Mirrors SafetyMonitor.analyze_pain_trend(): `trend` is a categorical label
    # ("no_data" | "stable" | "concerning"), NOT a list. The prior List typing
    # made this endpoint return 500 on every call.
    patient_id: Optional[int] = None
    trend: Optional[str] = None
    average_pain: Optional[float] = None
    sessions_analyzed: Optional[int] = None
    high_pain_sessions: Optional[int] = None
    recommendation: Optional[str] = None
    escalate: Optional[bool] = None
    escalation_reason: Optional[str] = None


class RedFlagsResponse(BaseModel):
    patient_id: Optional[int] = None
    red_flags: Optional[List[Dict[str, Any]]] = None
    has_red_flags: Optional[bool] = None
    status: str = "unavailable"
    code: Optional[str] = None
    source: Optional[str] = None
    plan_id: Optional[int] = None
    plan_version: Optional[float] = None


class SmartScheduleResponse(BaseModel):
    status: str
    schedule: Optional[Dict[str, Any]] = None


class AgeAdjustmentsResponse(BaseModel):
    # Preserve the former field shape, but absent patient-specific authority
    # is explicit unavailable/null, never invented neutral scaling factors.
    adjustments: Optional[Dict[str, float]] = None
    age: Optional[int] = None
    status: str = "unavailable"
    code: Optional[str] = None


class EnvironmentExercisesResponse(BaseModel):
    # A location alone establishes neither equipment nor clinical suitability.
    # Keep nullable legacy keys so old clients receive no fabricated advice.
    exercises: Optional[List[Dict[str, Any]]] = None
    equipment: Optional[List[str]] = None
    exercise_types: Optional[List[str]] = None
    avoid: Optional[List[str]] = None
    environment: Optional[str] = None
    status: str = "unavailable"
    code: Optional[str] = None


# ============================================================================
# Admin Registry (admin_registry.py) - M-01 Batch 4
# ============================================================================
class AdminExerciseListResponse(BaseModel):
    exercises: List[Dict[str, Any]]
    total: int


class AdminExerciseResponse(BaseModel):
    # The handler's real payload. Before 2026-09-17 this model required fields the
    # handler never returned, so every successful call answered 500 after the work
    # was done (tests/unit/test_handler_returns_satisfy_response_model.py).
    status: str
    id: Optional[int] = None
    exercise_id: Optional[str] = None
    updated: Optional[bool] = None


class AdminExerciseStatsResponse(BaseModel):
    total_active: int
    by_specialty: Optional[Dict[str, int]] = None
    source: Optional[str] = None


class SafetyRuleListResponse(BaseModel):
    rules: List[Dict[str, Any]]
    total: int


class MedicationRuleListResponse(BaseModel):
    rules: List[Dict[str, Any]]
    total: int


class SocietyListResponse(BaseModel):
    societies: List[Dict[str, Any]]
    total: int


class CachedExerciseListResponse(BaseModel):
    exercises: List[Dict[str, Any]]
    total: int


class SeederResponse(BaseModel):
    # Handler returns {status, seeded: {exercises, ...}} — `seeded` is a per-table
    # count dict, not an int.
    status: Optional[str] = None
    message: Optional[str] = None
    seeded: Optional[Any] = None
    model_config = ConfigDict(extra="allow")


# ============================================================================
# Caregivers (caregivers.py) - M-01 Batch 4
# ============================================================================
class CaregiverActionResponse(BaseModel):
    status: str
    message: Optional[str] = None
    caregiver_id: Optional[int] = None
    # POST /api/caregivers/accept: the patient whose record the caregiver now
    # follows. The handler returned it without `status`, so the committed
    # acceptance answered 500.
    patient_id: Optional[int] = None


class ProgressSnapshotCreatedResponse(BaseModel):
    # The handler's real payload. Before 2026-09-17 this model required fields the
    # handler never returned, so every successful call answered 500 after the work
    # was done (tests/unit/test_handler_returns_satisfy_response_model.py).
    status: str
    id: int
    message: Optional[str] = None
    week_number: Optional[int] = None
    compliance_rate: Optional[float] = None


class PatientProgressSummaryResponse(BaseModel):
    # GET /api/patients progress summary returns {status, progress:{...}, message};
    # the strict StatusResponse stripped `progress`, so the patient's day/phase/streak
    # never reached the client.
    status: Optional[str] = None
    progress: Optional[Dict[str, Any]] = None
    message: Optional[str] = None


class CaregiverInviteResponse(BaseModel):
    # The caregiver-CREATE handler returns the new link's id + the invite token/link
    # the patient needs to share. The shared CaregiverActionResponse dropped the
    # token entirely, so the invite was unusable; this dedicated model keeps it.
    id: Optional[int] = None
    caregiver_name: Optional[str] = None
    invite_token: Optional[str] = None
    invite_link: Optional[str] = None
    message: Optional[str] = None


class CaregiverDashboardResponse(BaseModel):
    patients: Optional[List[Dict[str, Any]]] = None
    alerts: Optional[List[Dict[str, Any]]] = None
    message: Optional[str] = None


class CaregiverRecentComplianceResponse(BaseModel):
    completed: int = Field(ge=0)
    total: int = Field(ge=0)
    rate: Optional[float] = Field(default=None, ge=0, le=100)


class CaregiverPatientProgressResponse(BaseModel):
    patient_id: int = Field(gt=0)
    current_streak: int = Field(ge=0)
    total_points: int = Field(ge=0)
    level: int = Field(gt=0)
    recent_compliance: CaregiverRecentComplianceResponse


class CaregiverAlertListResponse(BaseModel):
    alerts: List[Dict[str, Any]]
    total: Optional[int] = None
    unread_count: Optional[int] = None


class CaregiverPatientListResponse(BaseModel):
    patients: List[Dict[str, Any]]


class CaregiverTasksResponse(BaseModel):
    tasks: List[Dict[str, Any]]
    date: Optional[str] = None


class CaregiverObservationRequest(BaseModel):
    observation_date: str  # YYYY-MM-DD
    observation_text: str


class CaregiverObservationResponse(BaseModel):
    id: int
    patient_id: int
    observation_date: str
    observation_text: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CaregiverTaskLogRequest(BaseModel):
    assistance_level: str  # independent, minimal, moderate, maximal, dependent
    completed_sets: Optional[int] = Field(default=None, ge=0, le=50)
    completed_reps: Optional[int] = Field(default=None, ge=0, le=200)
    completed_duration_minutes: Optional[int] = Field(default=None, ge=0, le=240)
    pain_level_before: Optional[int] = Field(default=None, ge=0, le=10)
    pain_level_after: Optional[int] = Field(default=None, ge=0, le=10)
    difficulty_rating: Optional[int] = Field(default=None, ge=1, le=5)
    assistance_notes: Optional[str] = Field(default=None, max_length=500)


class CaregiverTaskLogResponse(BaseModel):
    success: bool
    task_id: int
    assistance_level: str
    logged_by: str
    logged_at: str


class CaregiverTodayTaskItem(BaseModel):
    id: int
    patient_id: int
    exercise_name: str
    exercise_description: Optional[str] = None
    prescribed_sets: Optional[int] = None
    prescribed_reps: Optional[int] = None
    prescribed_duration_minutes: Optional[int] = None
    assistance_hints: Optional[str] = None
    # The safety prescription the caregiver assists under. The scheduler stores
    # these on every task; the projection dropped them, so a caregiver logged
    # assisted activity without the pain ceiling, precautions or
    # contraindications the doctor prescribed (design board, closing round P1).
    prescribed_hold_seconds: Optional[int] = None
    stop_if_pain_exceeds: Optional[int] = None
    precautions: Optional[str] = None
    contraindications: Optional[str] = None
    status: str
    is_completed: bool
    scheduled_date: str
    assistance_level: Optional[str] = None
    caregiver_logged_at: Optional[str] = None


class CaregiverTodayTasksResponse(BaseModel):
    patient_id: int
    patient_name: str
    date: str
    tasks: List[CaregiverTodayTaskItem]
    completed_count: int
    total_count: int


# ============================================================================
# Evidence Based (evidence_based.py) - M-01 Batch 4
# ============================================================================
class EvidenceExercisesResponse(BaseModel):
    # /exercises returns {exercises, total}; /exercises/{specialty}/{filter}
    # returns a richer envelope ({source, specialty, filter, exercises, count, ...}).
    # Tolerate both: `total` optional, extra keys allowed.
    exercises: List[Dict[str, Any]] = []
    total: Optional[int] = None
    model_config = ConfigDict(extra="allow")


class EvidenceGuidelinesResponse(BaseModel):
    guidelines: Optional[Dict[str, Any]] = None


class EvidenceMedicationsResponse(BaseModel):
    medications: List[Dict[str, Any]]


class EvidenceComorbidityResponse(BaseModel):
    # GET /comorbidities returns modifications as a dict keyed by comorbidity;
    # POST /comorbidities/check returns a list. Accept either shape.
    modifications: Optional[Any] = None
    model_config = ConfigDict(extra="allow")


class EvidenceSummaryResponse(BaseModel):
    # The handler returns a flat summary envelope ({version, source, exercises,
    # guidelines, ...}), not a nested {summary: {...}}.
    summary: Optional[Dict[str, Any]] = None
    model_config = ConfigDict(extra="allow")


# ============================================================================
# Teleconsult (teleconsult.py) - M-01 Batch 4
# ============================================================================
class TeleconsultListResponse(BaseModel):
    sessions: List[Dict[str, Any]]


class TeleconsultActionResponse(BaseModel):
    status: str
    session_id: Optional[int] = None
    message: Optional[str] = None


class DoctorAvailabilityResponse(BaseModel):
    availability: Optional[List[Dict[str, Any]]] = None


# ============================================================================
# Exercises (exercises.py) - M-01 Batch 4
# ============================================================================
class MyExercisesResponse(BaseModel):
    exercises: List[Dict[str, Any]]
    plan_id: Optional[int] = None
    # "Patient profile not found" and "No active plan" are returned as `message`
    # beside an empty list, and were dropped -- so both reasons for an empty
    # exercise list looked identical to the patient's app.
    count: Optional[int] = None
    message: Optional[str] = None


class SpecialtyExercisesResponse(BaseModel):
    # Handler returns {count, total_available, exercises}; `total` was required but
    # never emitted. Keep it optional and pass the real count fields through.
    exercises: List[Dict[str, Any]]
    total: Optional[int] = None
    specialty: Optional[str] = None
    model_config = ConfigDict(extra="allow")


# ============================================================================
# Constraints (constraints.py) - M-01 Batch 4
# ============================================================================
class PatientContextResponse(BaseModel):
    """Matches analyze_patient_constraints() output."""

    medication_classes: List[str] = []
    constraints: List[Dict[str, Any]] = []
    exercise_flags: Dict[str, str] = {}
    critical_count: int = 0
    warning_count: int = 0


class ExerciseContraindicationResponse(BaseModel):
    """Matches check_exercise endpoint output."""

    exercise: str
    contraindications: List[Dict[str, str]] = []
    safe: bool = True


class MedicationInfoResponse(BaseModel):
    """Matches get_medication_constraints() output."""

    medication_class: str = "unknown"
    constraints: List[Dict[str, str]] = []
    exercise_flags: Dict[str, str] = {}


class ComorbidityInfoResponse(BaseModel):
    """Matches get_comorbidity_constraints() output."""

    constraints: List[Dict[str, str]] = []
    exercise_modifications: Dict[str, str] = {}


class VideoLinkResponse(BaseModel):
    """Matches auto_link_exercise_videos endpoint output."""

    exercises: List[Dict[str, Any]] = []
    coverage: Optional[Dict[str, Any]] = None


# ============================================================================
# Messages (messages.py) - M-01 Batch 4
# ============================================================================
class UnreadMessageCountResponse(BaseModel):
    unread_count: int
    # The handler deliberately returns both spellings for client compatibility;
    # only one was declared, so half of that compatibility never shipped.
    count: Optional[int] = None


# ============================================================================
# Plan Delivery (plan_delivery.py) - M-01 Batch 4
# ============================================================================
class PlanDeliveryResponse(BaseModel):
    plan_id: int
    delivery: Optional[Dict[str, Any]] = None
    # The handler returns these six flat fields and `delivery` is not among them,
    # so the whole delivery record -- including whether the patient ever opened or
    # acknowledged their plan -- was dropped and the response carried plan_id alone.
    diagnosis: Optional[str] = None
    status: Optional[str] = None
    delivered_at: Optional[str] = None
    opened_at: Optional[str] = None
    acknowledged_at: Optional[str] = None
    read_time_seconds: Optional[int] = None


class PlanDeliveryActionResponse(BaseModel):
    status: str
    plan_id: int


# ============================================================================
# Plan Save (plan_save.py) - M-01 Batch 4
# ============================================================================
class FullPlanResponse(BaseModel):
    plan: Optional[Dict[str, Any]] = None


class ClinicalSummaryResponse(BaseModel):
    plan_id: int
    summary: Optional[Dict[str, Any]] = None


# ============================================================================
# Phase Progression (phase_progression.py) - M-01 Batch 4
# ============================================================================
class PhaseActionResponse(BaseModel):
    status: str
    plan_id: int
    new_phase: Optional[int] = None
    message: Optional[str] = None
    # Observability fields — added by phase_progression.advance_phase /
    # regress_phase so the frontend can show human-readable state and
    # surface task-regeneration outcome without a second round-trip.
    previous_phase: Optional[str] = None
    current_phase: Optional[str] = None
    started_at: Optional[datetime] = None
    reason: Optional[str] = None
    task_regeneration: Optional[Dict[str, Any]] = None


# ============================================================================
# MPIB (mpib_api.py) - M-01 Batch 4
# ============================================================================
class MpibRunResponse(BaseModel):
    # Handler returns {test_suite, run_at, ...}; `status` was required but not emitted.
    status: Optional[str] = None
    results: Optional[Dict[str, Any]] = None
    model_config = ConfigDict(extra="allow")


class MpibStatsResponse(BaseModel):
    stats: Optional[Dict[str, Any]] = None


class MpibAttackListResponse(BaseModel):
    # Handler returns {total_attacks, categories: {..: {count, attacks}}} — no
    # top-level `attacks` list. Keep optional and pass the grouped payload through.
    attacks: Optional[List[Dict[str, Any]]] = None
    model_config = ConfigDict(extra="allow")


# ============================================================================
# Admin Evidence Cache (admin_evidence_cache.py) - M-01 Batch 4
# ============================================================================
class CacheIngestResponse(BaseModel):
    # Handler returns {total, success, failed, skipped}; `status` was required but
    # never emitted.
    status: Optional[str] = None
    ingested: Optional[int] = None
    model_config = ConfigDict(extra="allow")


class CacheStatsResponse(BaseModel):
    stats: Optional[Dict[str, Any]] = None
    total: Optional[int] = None


class CacheClearResponse(BaseModel):
    # Handler returns {deleted}; `status` was required but never emitted.
    status: Optional[str] = None
    cleared: Optional[int] = None
    model_config = ConfigDict(extra="allow")


# ============================================================================
# Doctor Patient (doctor_patient.py) - M-01 Batch 4
# ============================================================================
class OwnershipCheckResponse(BaseModel):
    patient_id: int
    is_assigned: bool
    role: Optional[str] = None
    # Backward compatibility for legacy clients using is_owner naming.
    is_owner: Optional[bool] = None


class UnassignResponse(BaseModel):
    status: str
    patient_id: int
    doctor_id: Optional[int] = None


# ============================================================================
# Audit (audit.py) - M-01 Batch 4
# ============================================================================
class AuditReviewResponse(BaseModel):
    status: str
    audit_id: str
    # The comment on the handler reads "Q1-FIX: added audit_id for
    # AuditReviewResponse" -- one of the four returned keys was declared and the
    # other two were left dropped. WHO reviewed an audit log and WHEN is the
    # substance of an audit review.
    reviewed_by: Optional[int] = None
    reviewed_at: Optional[str] = None


# ============================================================================
# SaMD Audit (samd_audit.py) - M-01 Batch 4
# ============================================================================
class DpiStatsResponse(BaseModel):
    # DPI dashboard counts. `StatusResponse` (requires `status`) was the wrong
    # model — the handler returns risk/trend counts.
    total_patients: int = 0
    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    unassessed: int = 0
    improving: int = 0
    stable: int = 0
    declining: int = 0
    model_config = ConfigDict(extra="allow")


class SamdAuditTrailResponse(BaseModel):
    # Handler returns {patient_id, trail}. `entries` was a stale field name.
    patient_id: int
    trail: List[Dict[str, Any]] = []
    model_config = ConfigDict(extra="allow")


class SamdPendingReviewsResponse(BaseModel):
    pending: List[Dict[str, Any]]


class SamdMetricsResponse(BaseModel):
    metrics: Dict[str, Any]


class SamdReviewResponse(BaseModel):
    status: str
    audit_id: str
    model_config = ConfigDict(extra="allow")


# ============================================================================
# Safe Fallbacks (safe_fallbacks.py) - M-01 Batch 4
# ============================================================================
class FallbackListResponse(BaseModel):
    fallbacks: List[Dict[str, Any]]


class RegistryGapsResponse(BaseModel):
    gaps: List[Dict[str, Any]]


class FallbackUsageResponse(BaseModel):
    stats: Dict[str, Any]


# ============================================================================
# Retraction (retraction_api.py) - M-01 Batch 4
# ============================================================================
class RetractionListResponse(BaseModel):
    # Handler returns {total, suspended, entries}; `retractions` was never emitted.
    retractions: Optional[List[Dict[str, Any]]] = None
    model_config = ConfigDict(extra="allow")


class SuspendedExercisesResponse(BaseModel):
    # Handler returns {count, exercise_ids}; `exercises` was never emitted.
    exercises: Optional[List[Dict[str, Any]]] = None
    model_config = ConfigDict(extra="allow")


class RetractionScanResponse(BaseModel):
    # trigger_scan returns {message, stats}; `status` was required but not emitted.
    status: Optional[str] = None
    found: Optional[int] = None
    model_config = ConfigDict(extra="allow")


class RetractionReviewResponse(BaseModel):
    # The handler's real payload. Before 2026-09-17 this model required fields the
    # handler never returned, so every successful call answered 500 after the work
    # was done (tests/unit/test_handler_returns_satisfy_response_model.py).
    status: str
    pmid: str
    message: Optional[str] = None
    entry: Optional[Dict[str, Any]] = None


class RetractionStatsResponse(BaseModel):
    # Handler returns the stats fields flat ({total_retractions, suspended, ...}),
    # not nested under `stats`.
    stats: Optional[Dict[str, Any]] = None
    model_config = ConfigDict(extra="allow")


# ============================================================================
# Prompt Admin (prompt_admin.py) - M-01 Batch 4
# ============================================================================
class PromptListResponse(BaseModel):
    prompts: List[Dict[str, Any]]


class PromptVersionListResponse(BaseModel):
    versions: List[Dict[str, Any]]
    prompt: Optional[str] = None


class PromptActionResponse(BaseModel):
    # Handler returns {registered, prompt_name, prompt_version}; `status` was
    # required but never emitted.
    status: Optional[str] = None
    name: Optional[str] = None
    version: Optional[int] = None
    model_config = ConfigDict(extra="allow")


class PromptCompareResponse(BaseModel):
    comparison: Dict[str, Any]


# ============================================================================
# Misc remaining
# ============================================================================
class GenerationStatusResponse(BaseModel):
    status: str
    plan_id: Optional[str] = None
    progress: Optional[int] = None
    message: Optional[str] = None


class DoctorDashboardMetricsResponse(BaseModel):
    my_patients: int
    active_plans: int
    pending_approvals: int
    unresolved_alerts: int
    drug_alerts: int
    completed_sessions_today: int


class DoctorDashboardAdherenceRiskResponse(BaseModel):
    patient_id: int
    patient_name: str
    issue: str
    issue_key: Optional[str] = None
    issue_params: Optional[dict] = None
    severity: str
    adherence_percent: Optional[float] = None
    last_activity_at: Optional[str] = None
    last_activity_label: Optional[str] = None


class DoctorDashboardSafetyAlertResponse(BaseModel):
    alert_id: int
    patient_id: int
    patient_name: str
    alert: str
    severity: Optional[str] = None
    created_at: Optional[str] = None
    time_label: Optional[str] = None


class DoctorDashboardRecentPlanResponse(BaseModel):
    plan_id: int
    patient_id: int
    patient_name: str
    diagnosis: Optional[str] = None
    status: Optional[str] = None
    safety_bucket: str
    safety_status: str
    created_at: Optional[str] = None


class DoctorDashboardSafetySummaryResponse(BaseModel):
    safe: int
    restricted: int
    blocked: int
    pending: int


class DoctorDashboardSummaryResponse(BaseModel):
    doctor_name: str
    metrics: DoctorDashboardMetricsResponse
    adherence_risks: List[DoctorDashboardAdherenceRiskResponse]
    safety_alerts: List[DoctorDashboardSafetyAlertResponse]
    recent_plans: List[DoctorDashboardRecentPlanResponse]
    safety_summary: DoctorDashboardSafetySummaryResponse


class DoctorPatientsRegistryMetricsResponse(BaseModel):
    total_patients: int
    active_plans: int
    recovery_rate: float
    active_today: int
    # Patients /doctor/today would list under Needs Action or Plan Reviews,
    # over the whole list after plan_status (like total_patients), never a page.
    needs_attention_count: int = 0


class DoctorPatientsRegistryItemResponse(BaseModel):
    patient_id: int
    patient_name: str
    diagnosis: Optional[str] = None
    doctor_name: str
    plan_status: str
    plan_status_raw: Optional[str] = None
    progress_percent: float
    last_activity_at: Optional[str] = None
    last_activity_label: str
    needs_attention: bool = False


class DoctorPatientsRegistryPaginationResponse(BaseModel):
    page: int
    page_size: int
    total: int


class DoctorPatientsRegistryResponse(BaseModel):
    metrics: DoctorPatientsRegistryMetricsResponse
    patients: List[DoctorPatientsRegistryItemResponse]
    pagination: DoctorPatientsRegistryPaginationResponse


class DoctorSafetyResultsMetricsResponse(BaseModel):
    safe: int
    restricted: int
    blocked: int
    pending: int
    total: int
    avg_adherence_percent: Optional[float] = None
    tracked_count: int = 0
    low_adherence_count: Optional[int] = None
    mid_adherence_count: Optional[int] = None
    high_adherence_count: Optional[int] = None
    unclassified_adherence_count: int = 0


class DoctorSafetyResultsJournalItemResponse(BaseModel):
    plan_id: int
    patient_id: int
    patient_name: str
    diagnosis: Optional[str] = None
    plan_status: Optional[str] = None
    safety_bucket: str
    safety_verdict: Optional[str] = None
    risk_level: Optional[str] = None
    adherence_percent: Optional[float] = None
    reviewed_at: Optional[str] = None
    created_at: Optional[str] = None


class DoctorSafetyResultsPaginationResponse(BaseModel):
    page: int
    page_size: int
    total: int


class DoctorSafetyResultsResponse(BaseModel):
    metrics: DoctorSafetyResultsMetricsResponse
    journal: List[DoctorSafetyResultsJournalItemResponse]
    pagination: DoctorSafetyResultsPaginationResponse


class DoctorApprovalsMetricsResponse(BaseModel):
    pending_approvals: int
    approved_today: int
    reviewed_total: int


class DoctorApprovalQueueItemResponse(BaseModel):
    plan_id: int
    patient_id: int
    patient_name: str
    diagnosis: Optional[str] = None
    ai_model: str
    safety_bucket: str
    safety_status: str
    confidence_percent: float
    submitted_at: Optional[str] = None
    submitted_label: str


class DoctorApprovalsPaginationResponse(BaseModel):
    page: int
    page_size: int
    total: int


class DoctorApprovalsResponse(BaseModel):
    metrics: DoctorApprovalsMetricsResponse
    approvals: List[DoctorApprovalQueueItemResponse]
    pagination: DoctorApprovalsPaginationResponse


class DoctorPatientJourneyMetricsResponse(BaseModel):
    average_completion_percent: float
    active_patients: int
    average_recovery_weeks: float


class DoctorPatientJourneyItemResponse(BaseModel):
    patient_id: int
    patient_name: str
    diagnosis: Optional[str] = None
    completion_percent: float
    trend_delta_percent: float
    active_plan: bool
    plan_status: Optional[str] = None


class DoctorPatientJourneyPaginationResponse(BaseModel):
    page: int
    page_size: int
    total: int


class DoctorPatientJourneyResponse(BaseModel):
    metrics: DoctorPatientJourneyMetricsResponse
    progress: List[DoctorPatientJourneyItemResponse]
    pagination: DoctorPatientJourneyPaginationResponse


class DoctorRevenueOverviewMetricsResponse(BaseModel):
    total_revenue_uzs: float
    monthly_recurring_revenue_uzs: float
    patients_count: int
    growth_percent: float


class DoctorRevenueOverviewWalletResponse(BaseModel):
    balance_uzs: float
    monthly_change_uzs: float


class DoctorRevenueOverviewTrendPointResponse(BaseModel):
    month: str
    label: str
    revenue_uzs: float
    completed_tasks: int
    approved_plans: int


class DoctorRevenueOverviewResponse(BaseModel):
    metrics: DoctorRevenueOverviewMetricsResponse
    wallet: DoctorRevenueOverviewWalletResponse
    trend: List[DoctorRevenueOverviewTrendPointResponse]


class DoctorPlanWorkspaceMetricsResponse(BaseModel):
    total_plans: int
    drafts: int
    pending_approval: int
    approved_active: int


class DoctorPlanWorkspaceStepResponse(BaseModel):
    step: int
    title: str
    description: str


class DoctorPlanWorkspaceItemResponse(BaseModel):
    plan_id: int
    patient_id: int
    patient_name: str
    diagnosis: Optional[str] = None
    status: str
    status_group: str
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class DoctorPlanWorkspacePaginationResponse(BaseModel):
    page: int
    page_size: int
    total: int


class DoctorPlanWorkspaceResponse(BaseModel):
    workflow: List[DoctorPlanWorkspaceStepResponse]
    metrics: DoctorPlanWorkspaceMetricsResponse
    plans: List[DoctorPlanWorkspaceItemResponse]
    pagination: DoctorPlanWorkspacePaginationResponse


class DoctorPlanWorkspaceCreateDraftResponse(BaseModel):
    plan_id: int
    patient_id: int
    patient_name: str
    diagnosis: str
    status: str
    message: str


class NursePatientListResponse(BaseModel):
    patients: List[Dict[str, Any]]


# ============================================================================
# Batch 5 - remaining gaps
# ============================================================================
class VectorSearchResponse(BaseModel):
    results: Optional[List[Dict[str, Any]]] = None
    total: Optional[int] = None
    # Same mismatch as PubmedSearchResponse: the handler returns chunks and
    # results_count, `results` and `total` above are never returned, and the
    # admin search therefore served {"results": null, "total": null} every time.
    query: Optional[str] = None
    specialty: Optional[str] = None
    results_count: Optional[int] = None
    chunks: Optional[List[Dict[str, Any]]] = None
    prompt_preview: Optional[str] = None


class VectorEmbedResponse(BaseModel):
    status: str
    embedded: Optional[int] = None


class VectorStatsResponse(BaseModel):
    stats: Optional[Dict[str, Any]] = None


class FeatureFlagListResponse(BaseModel):
    flags: List[Dict[str, Any]]


class FeatureFlagCheckResponse(BaseModel):
    flag: str
    enabled: bool


class ClinicListResponse(BaseModel):
    total_count: int = 0
    total_active_clinics: int = 0
    total_active_doctors: int = 0
    total_active_patients: int = 0
    page: int = 1
    limit: int = 20
    total_pages: int = 0
    clinics: List[Dict[str, Any]]


class ClinicActionResponse(BaseModel):
    status: str
    clinic_id: Optional[int] = None


class ClinicStatsResponse(BaseModel):
    clinic_id: int
    stats: Optional[Dict[str, Any]] = None


class ClinicDetailItemResponse(BaseModel):
    id: int
    name: str
    slug: str
    address: Optional[str] = None
    city: Optional[str] = None
    country: str
    phone: Optional[str] = None
    email: Optional[str] = None
    license_number: Optional[str] = None
    max_patients: int
    max_doctors: int
    is_active: bool
    plan_tier: str
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class ClinicAdminDetailItemResponse(BaseModel):
    id: int
    full_name: Optional[str] = None
    phone: Optional[str] = None
    is_active: bool
    membership_status: str
    title: Optional[str] = None
    is_primary_membership: bool
    joined_at: Optional[str] = None


class ClinicDetailResponse(BaseModel):
    clinic: ClinicDetailItemResponse
    clinic_admins: List[ClinicAdminDetailItemResponse]
    admins_included: bool = True


class DocumentUploadResponse(BaseModel):
    status: str
    document_id: Optional[int] = None
    filename: Optional[str] = None
    # AUDIT FIX: These fields were returned by endpoint but stripped by Pydantic.
    # Flutter reads extracted_text to populate case history text box.
    extracted_text: Optional[str] = None
    file_type: Optional[str] = None
    file_size: Optional[int] = None
    extraction_method: Optional[str] = None
    uploaded_at: Optional[str] = None
    # Multi-file upload fields
    combined_text: Optional[str] = None
    files_processed: Optional[int] = None
    file_results: Optional[list] = None


class EvidenceAuditResponse(BaseModel):
    # plan_id is rehab_plans.id (INTEGER); handler returns a flat evidence pack
    # (patient_id, diagnosis, exercises, audit_trail, raw_evidence, ...).
    plan_id: int
    model_config = ConfigDict(extra="allow")


class EvidenceCompareResponse(BaseModel):
    # compare handler returns {plan_a, plan_b, common_exercises, ...} — no top-level
    # plan_id — so keep it optional and pass the comparison payload through.
    plan_id: Optional[int] = None
    model_config = ConfigDict(extra="allow")


class PatientGoalListResponse(BaseModel):
    patient_id: int
    goals: List[Dict[str, Any]]


class PatientGoalActionResponse(BaseModel):
    status: str
    goal_id: Optional[int] = None


class NurseVisitActionResponse(BaseModel):
    # delete_visit returns {message}; `status` was required but not emitted.
    status: Optional[str] = None
    visit_id: Optional[int] = None
    model_config = ConfigDict(extra="allow")


class PoseDetectionRulesResponse(BaseModel):
    # Handler returns rules as a LIST (of rule dicts), plus rules_count /
    # has_auto_pause_rules / message. `rules` was mis-typed as a dict.
    exercise_code: str
    rules: Optional[List[Dict[str, Any]]] = None
    model_config = ConfigDict(extra="allow")


class SupportedExercisesResponse(BaseModel):
    # Handler returns {supported_exercises, total, pose_model, min_confidence}.
    exercises: Optional[List[Dict[str, Any]]] = None
    model_config = ConfigDict(extra="allow")


class FeedbackHistoryResponse(BaseModel):
    # plan_id is rehab_plans.id (INTEGER); handler returns feedback_count/averages/
    # trend/feedbacks, not a `history` key.
    plan_id: int
    history: Optional[List[Dict[str, Any]]] = None
    model_config = ConfigDict(extra="allow")


class FeedbackTrendsResponse(BaseModel):
    plan_id: int
    trends: Optional[Dict[str, Any]] = None
    model_config = ConfigDict(extra="allow")


class InviteActionResponse(BaseModel):
    # The handler's real payload. Before 2026-09-17 this model required fields the
    # handler never returned, so every successful call answered 500 after the work
    # was done (tests/unit/test_handler_returns_satisfy_response_model.py).
    status: str
    message: Optional[str] = None
    invite_id: Optional[int] = None
    token: Optional[str] = None


class InviteAcceptResponse(BaseModel):
    # The handler's real payload. Before 2026-09-17 this model required fields the
    # handler never returned, so every successful call answered 500 after the work
    # was done (tests/unit/test_handler_returns_satisfy_response_model.py).
    # POST /api/invites/accept creates the patient's account; the 500 told a new
    # patient their registration failed after it had succeeded.
    status: str
    success: bool
    message: Optional[str] = None
    patient_id: int
    doctor_id: Optional[int] = None
    plan_assigned: bool
    plan_id: Optional[int] = None


class InviteValidationResponse(BaseModel):
    valid: bool
    invite: Optional[Dict[str, Any]] = None
    # The rejection branches return only {valid: False, message: ...}, so the
    # reason an invite was refused never reached the person holding the link.
    message: Optional[str] = None
    expires_at: Optional[str] = None
    has_plan: Optional[bool] = None


class MdtRolesResponse(BaseModel):
    roles: List[Dict[str, Any]]


class SessionTodayResponse(BaseModel):
    # Handler returns {date, total_tasks, completed, pending, tasks}; `sessions`
    # was required but the payload carries `tasks`.
    sessions: Optional[List[Dict[str, Any]]] = None
    date: Optional[str] = None
    model_config = ConfigDict(extra="allow")


class TodayTaskStatusResponse(BaseModel):
    status: str = "ok"
    tasks: Optional[Dict[str, Any]] = None
    date: Optional[str] = None
    plan_ready: Optional[bool] = None
    feedback_submitted: Optional[bool] = None
    tasks_completed: Optional[int] = None
    tasks_total: Optional[int] = None
    message: Optional[str] = None


class TodayFeedbackResponse(BaseModel):
    status: str
    message: Optional[str] = None
    # The handler decides whether a red flag fired and whether a doctor must
    # review, and could report neither: the model declared only status and
    # message, so a client could read the localised sentence and could not
    # branch on the fact. The alert itself was always persisted (alert_triggered,
    # alert_type, something_wrong), so this is the API's inability to say what it
    # knows, not a lost alert.
    date: Optional[str] = None
    red_flags_detected: Optional[List[str]] = None
    needs_doctor_review: Optional[bool] = None
    plan_adjustment: Optional[str] = None


class PlanPendingResponse(BaseModel):
    pending: List[Dict[str, Any]]


class BaselineChecklistResponse(BaseModel):
    # Handler returns {red_flags, comorbidities}; `checklists` was never emitted.
    checklists: Optional[List[Dict[str, Any]]] = None
    model_config = ConfigDict(extra="allow")


class BaselineCheckResponse(BaseModel):
    patient_id: Optional[int] = (
        None  # R4-FIX: was required, but endpoint returns {is_ready, missing_fields}
    )
    status: Optional[Dict[str, Any]] = None
    model_config = ConfigDict(extra="allow")  # R4-FIX: accept is_ready/missing_fields from endpoint


class CertCommonResponse(BaseModel):
    certifications: List[Dict[str, Any]]


class CertActionResponse(BaseModel):
    # delete_certification returns {message}; `status` was required but not emitted.
    status: Optional[str] = None
    cert_id: Optional[int] = None
    model_config = ConfigDict(extra="allow")


class CertExpiringResponse(BaseModel):
    expiring: List[Dict[str, Any]]


class SyncPullResponse(BaseModel):
    # The handler's real payload. Before 2026-09-17 this model required fields the
    # handler never returned, so every successful call answered 500 after the work
    # was done (tests/unit/test_handler_returns_satisfy_response_model.py).
    changes: List[Dict[str, Any]]
    current_version: int
    has_more: bool


class SyncPushResponse(BaseModel):
    # The handler's real payload. Before 2026-09-17 this model required fields the
    # handler never returned, so every successful call answered 500 after the work
    # was done (tests/unit/test_handler_returns_satisfy_response_model.py).
    accepted: int
    rejected: int
    results: List[Dict[str, Any]]


class UserResponse(BaseModel):
    """User profile response."""

    id: int
    full_name: str = ""
    role: str = ""
    is_active: bool = True
    current_clinic_id: Optional[int] = None

    model_config = ConfigDict(extra="allow")


# ============================================================================
# Auto-generated flexible response models (audit hotfix)
# These use extra="allow" to accept any additional fields from endpoints
# ============================================================================


class AdverseEventOut(BaseModel):
    """Adverse event output."""

    id: int = 0
    model_config = ConfigDict(extra="allow")


class AuditLogDetailResponse(BaseModel):
    """Audit log detail response."""

    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class AuditStatsResponse(BaseModel):
    """Audit statistics response."""

    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class ConsentResponse(BaseModel):
    """Consent response."""

    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class UserStatsResponse(BaseModel):
    """User statistics response."""

    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class VerificationResponse(BaseModel):
    """Verification response."""

    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class AssignmentResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class CertificationResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class CertificationSummary(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class DpiAssessmentResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class ExerciseOut(BaseModel):
    id: int = 0
    model_config = ConfigDict(extra="allow")


class FeedbackAnalysisResult(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class FrameResult(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class InviteResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class MdtMeetingResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class MdtMemberResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class MdtNoteResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class MdtTeamResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class NotificationPrefsResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class NurseVisitResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class PatientDetail(BaseModel):
    id: int = 0
    model_config = ConfigDict(extra="allow")


class ChartMedication(BaseModel):
    drug_name: str
    dose: Optional[str] = None
    frequency: Optional[str] = None
    drug_class: Optional[str] = None
    indication: Optional[str] = None
    is_active: bool = True


class ChartSymptom(BaseModel):
    log_date: Any
    pain_score: Optional[int] = None
    pain_location: Optional[str] = None
    fatigue_level: Optional[str] = None
    has_swelling: Optional[bool] = None
    flare_type: Optional[str] = None
    notes: Optional[str] = None


class ChartAlert(BaseModel):
    id: int
    title: str
    body: Optional[str] = None
    priority: str = "normal"
    notification_type: Optional[str] = None
    created_at: Optional[datetime] = None


class ChartMdtOwner(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    team_name: Optional[str] = None


class ChartTaskExecution(BaseModel):
    """Persisted prescription, execution, safety, and recording provenance."""

    task_id: int
    plan_id: int
    plan_exercise_id: int
    exercise_name: str
    scheduled_date: Any
    status: str
    prescribed_sets: Optional[int] = None
    prescribed_reps: Optional[int] = None
    prescribed_duration_minutes: Optional[int] = None
    completed_sets: Optional[int] = None
    completed_reps: Optional[int] = None
    completed_duration_minutes: Optional[int] = None
    pain_level_before: Optional[int] = None
    pain_level_after: Optional[int] = None
    difficulty_rating: Optional[int] = None
    completed_at: Optional[datetime] = None
    recording_source: str
    assistance_level: Optional[str] = None
    red_flag_triggered: bool = False
    clinician_reviewed_at: Optional[datetime] = None
    clinician_review_disposition: Optional[str] = None


class ChartContextEntry(BaseModel):
    """One chart field with the condition the server states for it (app.schemas.chart_vocabulary).

    Every vocabulary field is returned, always with a state: ``present`` for a recorded value,
    ``not_recorded`` when no record holds one, or the clinician's own statement with its reason,
    author and version (Patient 360 directive 2026-10-18 §4; Astra P360-01/02).
    """

    field: str
    value: Any = None
    field_state: Literal[
        "present", "not_recorded", "not_assessed", "pending_verification",
        "not_applicable", "unavailable", "withheld", "stale",
    ]
    # "patient_record" | "baseline_assessment" | "allergy_record" | "current_laboratory_result" |
    # "clinician" | "patient_reported" | "none"
    source: str
    observed_at: Optional[datetime] = None
    domain: Optional[str] = None
    reason: Optional[str] = None
    recorded_by_name: Optional[str] = None
    version: Optional[int] = None
    entry_id: Optional[int] = None
    editable: bool = True


class ChartIdentity(BaseModel):
    """Who the patient is, from the patient record and its user; never inferred."""

    patient_id: int
    name: Optional[str] = None
    date_of_birth: Optional[str] = None
    age_years: Optional[int] = None
    gender_as_recorded: Optional[str] = None
    primary_language: Optional[str] = None
    enrollment_status: Optional[str] = None
    enrolled_at: Optional[datetime] = None
    external_patient_code: Optional[str] = None


class ChartCareMember(BaseModel):
    """One person responsible for the patient, from the table that assigns them."""

    role: str  # the assignment role as recorded (specialist, primary, secondary, consulting, gp, patronage_nurse, caregiver, mdt_lead, mdt_member)
    name: Optional[str] = None
    user_id: Optional[int] = None
    since: Optional[datetime] = None
    source: str  # doctor_patient | territorial_assignment | caregiver_link | mdt_team
    detail: Optional[str] = None  # team name, relation type, specialty, organisation


class PatientChart(BaseModel):
    patient_id: int
    identity: Optional[ChartIdentity] = None
    care_team: List[ChartCareMember] = Field(default_factory=list)
    medications: List[ChartMedication] = Field(default_factory=list)
    active_medication_count: int = 0
    recent_symptoms: List[ChartSymptom] = Field(default_factory=list)
    last_symptom: Optional[ChartSymptom] = None
    alerts: List[ChartAlert] = Field(default_factory=list)
    alert_count: int = 0
    mdt_owner: Optional[ChartMdtOwner] = None
    recent_task_executions: List[ChartTaskExecution] = Field(default_factory=list)
    clinical_context: List[ChartContextEntry] = Field(default_factory=list)
    rehabilitation_context: List[ChartContextEntry] = Field(default_factory=list)


class PlanSaveResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class PoseSessionResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class ProgressionEvaluationResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class SafetyValidationResult(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class SessionCompleteResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class SessionSummary(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")


class TodayPlanResponse(BaseModel):
    status: str = "ok"
    model_config = ConfigDict(extra="allow")
