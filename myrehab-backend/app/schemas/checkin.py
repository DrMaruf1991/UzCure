from datetime import date, datetime
from typing import Optional, Literal, Dict, Any
from pydantic import BaseModel, ConfigDict, Field


class DailyCheckIn(BaseModel):
    pain_score: Optional[int] = Field(None, ge=0, le=10)
    pain_location: Optional[str] = None
    fatigue_level: Optional[Literal["low", "medium", "high"]] = None
    has_swelling: Optional[bool] = None
    swelling_location: Optional[str] = None
    felt_safe: Optional[bool] = None
    mood_score: Optional[int] = Field(None, ge=1, le=10)
    notes: Optional[str] = None


class SomethingWrong(BaseModel):
    description: str = Field(..., min_length=1, max_length=1000)
    severity: Optional[str] = "high"


class CheckInResponse(BaseModel):
    id: int
    log_date: date
    pain_score: Optional[int] = None
    fatigue_level: Optional[str] = None
    has_swelling: Optional[bool] = None
    something_wrong: Optional[bool] = None
    tasks_completed: Optional[int] = 0
    tasks_assigned: Optional[int] = 0
    completion_rate: Optional[float] = 0.0
    alert_triggered: Optional[bool] = False
    flare_type: Optional[str] = None
    flare_reason: Optional[str] = None
    recommended_action: Optional[Dict[str, Any]] = None
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class SomethingWrongResponse(BaseModel):
    message: str
    alert_sent: bool
    flare_type: Optional[str] = None
    action: str = ""


class TodayCheckinResponse(BaseModel):
    has_checked_in: bool = False
    streak: int = 0
    pain_score: Optional[int] = None
    fatigue_level: Optional[str] = None
    mood_score: Optional[int] = None
    notes: Optional[str] = None
    log_date: Optional[str] = None
    # The handler computes a flare classification + recommended action for the
    # day's check-in; declare them so they are not dropped by response validation.
    flare_type: Optional[str] = None
    # The day's review / care-team notice state (app.services.checkin_review),
    # the same projection the check-in POST and history reads return.
    recommended_action: Optional[Dict[str, Any]] = None


class PendingCheckinItem(BaseModel):
    id: int
    patient_id: int
    log_date: str
    pain_score: Optional[int] = None
    something_wrong: Optional[bool] = None
    alert_triggered: Optional[bool] = None
    flare_type: Optional[str] = None
    created_at: Optional[str] = None
