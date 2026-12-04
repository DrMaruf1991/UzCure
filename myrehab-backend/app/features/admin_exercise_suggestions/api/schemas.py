"""Schemas for the admin AI-suggested-exercise review queue."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class AiSuggestedExerciseRow(BaseModel):
    id: int
    name: str
    condition: Optional[str]
    doctor_id: int
    clinic_id: int
    plan_job_id: str
    status: Literal["pending_review", "approved", "rejected"]
    promoted_to_exercise_id: Optional[str]
    created_at: str
    reviewed_at: Optional[str]
    admin_note: Optional[str]


class AiSuggestedListResponse(BaseModel):
    total: int
    items: list[AiSuggestedExerciseRow]


class AiSuggestedReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["approved", "rejected"]
    admin_note: Optional[str] = Field(default=None, max_length=1000)
    promoted_to_exercise_id: Optional[str] = Field(default=None, max_length=100)
