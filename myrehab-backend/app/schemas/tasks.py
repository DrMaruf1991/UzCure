"""
Task Schemas
============
Pydantic models for daily tasks API.
"""

from datetime import datetime, date
from typing import Optional, List, Literal
from pydantic import BaseModel, Field


# ==============================================================================
# PLAN EXERCISE SCHEMAS
# ==============================================================================


class PlanExerciseOut(BaseModel):
    """Schema for returning a plan exercise (v0.6.0 with video)."""

    id: int
    plan_id: int
    exercise_name: str
    exercise_description: Optional[str] = None
    target_area: Optional[str] = None

    # Video binding (v0.6.0)
    video_url: Optional[str] = None
    thumbnail_url: Optional[str] = None
    video_source: Optional[str] = None

    # Prescription
    sets: int
    reps: int
    hold_seconds: Optional[int] = None
    duration_minutes: Optional[int] = None
    frequency: str

    # Safety (v0.6.0)
    stop_if_pain_exceeds: Optional[int] = None
    precautions: Optional[str] = None

    sort_order: int
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


# ==============================================================================
# DAILY TASK SCHEMAS
# ==============================================================================

TaskStatus = Literal["pending", "completed", "skipped", "partial"]


class DailyTaskOut(BaseModel):
    """Schema for returning a daily task (v0.6.0 with video & safety)."""

    id: int
    patient_id: int
    plan_id: int
    plan_exercise_id: int
    scheduled_date: date

    # Exercise info
    exercise_name: str
    exercise_description: Optional[str] = None
    prescribed_sets: int
    prescribed_reps: int
    prescribed_hold_seconds: Optional[int] = None
    prescribed_duration_minutes: Optional[int] = None

    # Video binding (v0.6.0)
    exercise_video_url: Optional[str] = None
    exercise_thumbnail_url: Optional[str] = None
    video_source: Optional[str] = None

    # Safety thresholds (v0.6.0)
    stop_if_pain_exceeds: Optional[int] = None
    precautions: Optional[str] = None

    # Status & completion
    status: str
    completed_sets: Optional[int] = None
    completed_reps: Optional[int] = None
    completed_duration_minutes: Optional[int] = None

    # Patient feedback
    pain_level_before: Optional[int] = None
    pain_level_after: Optional[int] = None
    difficulty_rating: Optional[int] = None
    patient_notes: Optional[str] = None

    # Red flag tracking (v0.6.0)
    red_flag_triggered: bool = False
    red_flag_reason: Optional[str] = None

    # Entry type: "exercise" (physical demo) or "education" (info card)
    entry_type: str = "exercise"

    # Timestamps
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class TaskStartRequest(BaseModel):
    """Schema for starting a task (optional pre-exercise pain level)."""

    pain_level_before: Optional[int] = Field(default=None, ge=0, le=10)


class TaskCompleteRequest(BaseModel):
    """Schema for completing a task."""

    completed_sets: Optional[int] = Field(default=None, ge=0, le=50)
    completed_reps: Optional[int] = Field(default=None, ge=0, le=200)
    completed_duration_minutes: Optional[int] = Field(default=None, ge=0, le=240)
    pain_level_after: Optional[int] = Field(default=None, ge=0, le=10)
    difficulty_rating: Optional[int] = Field(default=None, ge=1, le=5)
    patient_notes: Optional[str] = Field(default=None, max_length=500)
    status: TaskStatus = "completed"  # completed, partial, skipped


class TaskSkipRequest(BaseModel):
    """Schema for skipping a task."""

    reason: Optional[str] = Field(default=None, max_length=500)


class TodayTasksResponse(BaseModel):
    """Schema for today's tasks summary."""

    date: date
    total_tasks: int
    completed_tasks: int
    pending_tasks: int
    skipped_tasks: int
    completion_percentage: float
    tasks: List[DailyTaskOut]


class TaskProgressOut(BaseModel):
    """Schema for task completion progress."""

    task_id: int
    status: str
    completed_at: Optional[datetime] = None
    message: str
