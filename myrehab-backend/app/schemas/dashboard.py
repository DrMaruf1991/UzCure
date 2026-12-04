"""Patient Dashboard response schemas."""

from pydantic import BaseModel, model_validator
from typing import Optional, List, Dict, Any


class DashboardTodayResponse(BaseModel):
    """Today for the patient: the day's tasks AND the plan/safety state they depend on.

    This model used to declare only tasks/completed/total/streak, and FastAPI
    serializes through it, so every other key PlanSlicer.get_patient_today() returns
    was dropped on the wire: a held day reached the patient as "no tasks" without its
    safety_hold and reason, a paused or absent plan as an empty day. The plan and
    safety fields are Optional with no default state: a payload that says nothing
    about a hold is not reported as "no hold".
    """

    tasks: List[Dict[str, Any]] = []
    # Kept as ints for existing clients (the mobile API serves this router); taken
    # from the day's real progress counts, never left at the schema default.
    completed: int = 0
    total: int = 0
    # Full exercise days in a row, set by the route from adherence.current_streak
    # (a rest day neither breaks nor adds; today in progress does not break it).
    streak: int = 0

    has_plan: Optional[bool] = None
    # `message`, `ramp_up_note` and `safety_hold_reason` are English sentences kept
    # for existing clients. A client in the reader's language builds its copy from
    # the structured fields: message_code, pause_reason_code, rest_message_authored,
    # ramp_up_day/ramp_up_total and safety_alerts (type, value, threshold).
    message: Optional[str] = None
    message_code: Optional[str] = None
    plan_id: Optional[int] = None
    plan_status: Optional[str] = None
    is_paused: Optional[bool] = None
    pause_reason: Optional[str] = None
    pause_reason_code: Optional[str] = None
    date: Optional[str] = None
    day_type: Optional[str] = None
    rest_message: Optional[str] = None
    rest_message_authored: Optional[bool] = None
    ramp_up_active: Optional[bool] = None
    ramp_up_day: Optional[int] = None
    ramp_up_total: Optional[int] = None
    ramp_up_note: Optional[str] = None
    safety_hold: Optional[bool] = None
    safety_hold_reason: Optional[str] = None
    safety_alerts: Optional[List[Dict[str, Any]]] = None
    safety_review_update: Optional[Dict[str, Any]] = None
    progress: Optional[Dict[str, Any]] = None

    @model_validator(mode="before")
    @classmethod
    def _counts_from_progress(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("progress"), dict):
            data = dict(data)
            for key in ("total", "completed"):
                value = data["progress"].get(key)
                if key not in data and isinstance(value, int):
                    data[key] = value
        return data


class DashboardPreviewResponse(BaseModel):
    days: List[Dict[str, Any]] = []
    total_days: int = 0


class DashboardWindowResponse(BaseModel):
    """Full-detail rolling window (today + next N-1 days). Each day's tasks carry
    full detail (sets/reps/video), unlike the limited DashboardPreviewResponse."""

    has_plan: bool = True
    plan_id: Optional[int] = None
    plan_status: Optional[str] = None
    is_paused: bool = False
    window_days: int = 0
    max_window_days: int = 0
    safety_hold: bool = False
    days: List[Dict[str, Any]] = []


class DashboardProgressResponse(BaseModel):
    overall_completion: float = 0.0
    phase_progress: List[Dict[str, Any]] = []
    weekly_trend: List[Dict[str, Any]] = []


class DashboardPhasesResponse(BaseModel):
    current_phase: int = 1
    total_phases: int = 1
    phases: List[Dict[str, Any]] = []


class UnlockCheckResponse(BaseModel):
    can_unlock: bool = False
    criteria_met: List[str] = []
    criteria_remaining: List[str] = []


class VisibilityResponse(BaseModel):
    status: str = "success"
    message: str = ""
    plan_id: int = 0
    # update_visibility_config returns the config it just wrote; undeclared, it was
    # discarded, so a caller could not read back the rules it had set.
    config: Optional[Dict[str, Any]] = None


class PhaseActionResponse(BaseModel):
    status: str = "success"
    message: str = ""
    phase_number: Optional[int] = None
    # Both lock and unlock carry the doctor's reason, and it was dropped -- so the
    # record of WHY progression was locked after a safety review never left the API.
    reason: Optional[str] = None


class StreakResponse(BaseModel):
    current_streak: int = 0
    longest_streak: int = 0
    total_completed_days: int = 0


class AdaptiveStatusResponse(BaseModel):
    adjusted: bool = False
    message: str = ""
    adjustments: List[Dict[str, Any]] = []
    # The patient was told their workout had been adjusted and not why, how many
    # tasks it touched, or what changed: reason, task_count and sample_change were
    # all computed and all discarded. `reason` is the machine-readable cause behind
    # the localised sentence (red_flag_or_severe_pain, consecutive_high_pain, ...).
    reason: Optional[str] = None
    task_count: Optional[int] = None
    sample_change: Optional[Dict[str, Any]] = None
