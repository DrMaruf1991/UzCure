"""
Plan response schemas — Contract-first for backend/frontend sync.
"""

from pydantic import BaseModel, Field, ConfigDict, field_validator
from typing import Optional, List, Dict, Any, Union
from datetime import datetime, timezone


class ExerciseResponse(BaseModel):
    exercise_id: str
    canonical_name: str
    body_region: Optional[str] = None
    sets: Optional[str] = None
    reps: Optional[str] = None
    hold_time: Optional[str] = None
    frequency: Optional[str] = None
    video_url: Optional[str] = None
    evidence_level: Optional[str] = None
    evidence_source: Optional[str] = None
    precautions: Optional[List[str]] = None

    model_config = ConfigDict(from_attributes=True)


class PhaseResponse(BaseModel):
    phase_number: int
    phase_name: str
    duration_weeks: Optional[int] = None
    focus: Optional[str] = None
    exercises: List[ExerciseResponse] = []
    clinical_goals: Optional[List[str]] = None
    milestone_criteria: Optional[List[str]] = None

    model_config = ConfigDict(from_attributes=True)


class CoverageScoreResponse(BaseModel):
    overall_score: float = Field(ge=0, le=100)
    registry_coverage: float
    evidence_quality: float
    requires_manual_review: bool
    warnings: List[str] = []


class PlanGenerateResponse(BaseModel):
    """Contract-first response for plan generation."""

    success: bool
    plan_id: Optional[int] = None
    engine_version: str
    plan_status: str  # draft, active, blocked
    diagnosis: Optional[str] = None
    specialty_detected: Optional[str] = None
    total_phases: int = 0
    coverage_score: Optional[CoverageScoreResponse] = None
    safety_verdict: Optional[str] = None  # BLOCK, RESTRICT, OK
    provider_used: Optional[str] = None  # claude, openai, gemini
    phases: List[PhaseResponse] = []
    warnings: List[str] = []
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )  # P2-4 FIX: was naive

    model_config = ConfigDict(from_attributes=True)


class PlanSummaryResponse(BaseModel):
    """Lightweight plan summary for lists."""

    plan_id: int
    patient_id: int
    diagnosis: str
    status: str
    total_phases: int
    current_phase: int
    is_approved: bool
    coverage_score: Optional[float] = None
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


# -- Plans endpoint response models --------------------------


class PlanListItem(BaseModel):
    plan_id: int
    diagnosis: Optional[str] = None
    status: str = "pending"
    created_at: Optional[datetime] = None
    # FLOW-012. This list is where a client decides which rows are history.
    # Every row here is `delivered`/`active`, including the versions that were
    # replaced, so status could never make that distinction.
    is_current_version: bool = True
    superseded_by_plan_id: Optional[int] = None


class ActivePlanExercise(BaseModel):
    exercise_id: Optional[str] = None
    name: Optional[str] = None
    sets: Optional[int] = None
    reps: Optional[str] = None
    hold_seconds: Optional[int] = None
    frequency: Optional[str] = None


class ApprovedPlanOmission(BaseModel):
    section: str
    reason: str


class ActivePlanDetail(BaseModel):
    plan_id: int
    is_approved: bool = False
    version_number: float = 1.0
    # FLOW-012. A replaced plan keeps `status="delivered"`, so status alone
    # never told a client whether it was reading the live plan or a version
    # the clinician had already superseded. These two fields are the answer,
    # and they travel together: `superseded_by_plan_id` names the plan to link
    # to whenever `is_current_version` is false.
    is_current_version: bool = True
    superseded_by_plan_id: Optional[int] = None
    approved_at: Optional[datetime] = None
    approved_by_id: Optional[int] = None
    delivered_at: Optional[datetime] = None
    planned_start_date: Optional[datetime] = None
    earliest_start_days: int = 0
    latest_start_days: int = 14
    diagnosis: Optional[str] = None
    condition_name: Optional[str] = None
    status: str = "active"
    created_at: Optional[datetime] = None
    start_date: Optional[datetime] = None
    expected_end_date: Optional[datetime] = None
    # A plan whose length nobody recorded is not an eight-week plan, and the
    # column is nullable (rehab_plan.py:128) with the writer setting None when
    # the generator gives no total. `int = 8` made GET /plans/my/active and
    # /my/current answer 500 for exactly those patients, while main's own web
    # client already expects null. Production has carried Optional since
    # 32188c53; this restores it.
    duration_weeks: Optional[int] = None
    total_phases: int = 1
    current_phase_number: int = 1
    ai_model_version: Optional[str] = None
    ai_provider: Optional[str] = None
    # The language this plan was generated and clinician-approved in.
    #
    # Its clinical text is served verbatim in this language, deliberately:
    # re-translating approved clinical content at render time would show the
    # patient words no clinician approved. Surfacing the language lets the
    # interface say so when it differs from the reader's, instead of showing
    # a stop instruction they may not be able to read with no explanation.
    output_language: Optional[str] = None
    patient_summary: str = ""
    reassessment: List[str] = Field(default_factory=list)
    uncertainty: List[str] = Field(default_factory=list)
    omitted_sections: List[ApprovedPlanOmission] = Field(default_factory=list)
    # Patient-visible, doctor-approved care instructions.  Keep this response
    # model aligned with endpoints/plans.py: FastAPI serializes through this
    # class, so an omitted field here is silently lost on the wire even when the
    # endpoint composed it correctly.
    exercises: List[Dict[str, Any]] = Field(default_factory=list)
    phases: List[Dict[str, Any]] = Field(default_factory=list)
    short_term_goals: List[Any] = Field(default_factory=list)
    long_term_goals: List[Any] = Field(default_factory=list)
    red_flags: List[Any] = Field(default_factory=list)
    diet_recommendations: Dict[str, Any] = Field(default_factory=dict)
    guideline_references: List[Any] = Field(default_factory=list)
    equipment_needed: List[Any] = Field(default_factory=list)
    daily_schedule: Dict[str, Any] = Field(default_factory=dict)
    pain_fatigue_management: Dict[str, Any] = Field(default_factory=dict)
    motivational_milestones: List[Any] = Field(default_factory=list)


class ActivePlanResponse(BaseModel):
    status: str
    plan: Optional[ActivePlanDetail] = None


class PatientPlanItem(BaseModel):
    plan_id: int
    diagnosis: Optional[str] = None
    plan_text: Optional[str] = None
    status: Optional[str] = None
    is_approved: Optional[bool] = None
    # The column is a Float and each new version adds 0.1, so a second plan is
    # 1.1. A whole version still leaves as an integer for clients that read one.
    version_number: Optional[Union[int, float]] = None
    created_at: Optional[datetime] = None
    current_phase_number: Optional[int] = None
    total_phases: Optional[int] = None

    @field_validator("version_number", mode="before")
    @classmethod
    def _whole_versions_stay_integers(cls, value: Any) -> Any:
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value


class TemplatesResponse(BaseModel):
    templates: List[Dict[str, Any]]
    total: int


class PlanActionResponse(BaseModel):
    status: str = "success"
    message: str = ""
    planned_start_date: Optional[str] = None
    schedule_shift_days: Optional[int] = None
    # set-start-date: the plan's status after the choice, and whether choosing
    # today (or an earlier allowed day) activated it at once.
    plan_status: Optional[str] = None
    activated: Optional[bool] = None
    delay_reason: Optional[str] = None
    delay_count: Optional[int] = None
    # What happened to the care-team notice this action sent (care_team_notice
    # state: delivered / inbox / failed / unconfirmed); None when none was due.
    care_team_notice: Optional[str] = None
    can_still_self_delay: Optional[bool] = None
    pause_reason: Optional[str] = None
    pause_count: Optional[int] = None
    max_pause_days: Optional[int] = None
    safety_check_on_resume: Optional[bool] = None
    gentle_reminders: Optional[bool] = None
    pause_duration_days: Optional[int] = None
    total_pause_days: Optional[int] = None
    schedule_shifted_by: Optional[int] = None


class ScheduleStatusResponse(BaseModel):
    status: str = "success"
    plan_status: Optional[str] = None
    planned_start_date: Optional[str] = None
    actual_start_date: Optional[str] = None
    original_start_date: Optional[str] = None
    schedule_shift_days: int = 0
    earliest_start_days: int = 0
    latest_start_days: int = 14
    days_since_delivery: Optional[int] = None
    delay_reason: Optional[str] = None
    delay_count: int = 0
    is_paused: Optional[bool] = None
    pause_reason: Optional[str] = None
    pause_count: int = 0
    total_pause_days: int = 0
    # FLOW-012: which version the caller asked about, and what replaced it.
    # The endpoint accepts any plan id the patient may READ, so without these a
    # client could not tell a replaced version's schedule from the live one's.
    is_current_version: bool = True
    superseded_by_plan_id: Optional[int] = None
    # Composed by the endpoint since it was written, and silently erased on the
    # wire because this model never declared them — FastAPI serializes through
    # this class. `can_start_now` in particular is the field the client uses to
    # decide whether to offer the start action at all, so a missing value left
    # that decision to be re-invented client-side.
    #
    # Declared NON-nullable although every source column is nullable: these are
    # yes/no flags and a client asking "may I start?" has no use for `null`.
    # The endpoint normalizes at the boundary, and an enabled ramp-up with NULL
    # days used to fail response validation outright. Tightening them costs
    # nothing because no client ever received them. `is_paused` above keeps its
    # `Optional` declaration deliberately: it has always been on the wire, and
    # narrowing a live field is a contract change rather than a fix.
    ramp_up_enabled: bool = False
    ramp_up_days: int = 0
    patient_can_self_delay: bool = False
    can_start_now: bool = False


class DoctorConfigResponse(BaseModel):
    status: str = "success"
    message: str = ""
    config: Dict[str, Any] = {}


class NudgeItem(BaseModel):
    type: str
    priority: int
    title: str
    message: str
    icon: str = "info"
    color: str = "#2196F3"


class NudgesResponse(BaseModel):
    nudges: List[NudgeItem] = []
    count: int = 0
