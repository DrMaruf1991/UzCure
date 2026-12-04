"""Exercises Schemas"""

from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, ConfigDict


class ExerciseCreate(BaseModel):
    name: str
    description: Optional[str] = None
    category: str
    difficulty: str = "moderate"
    video_url: Optional[str] = None
    instructions: Optional[List[str]] = None


class ExerciseResponse(BaseModel):
    id: int
    name: str
    category: str
    difficulty: str
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class PlanExerciseCreate(BaseModel):
    plan_id: int
    exercise_id: int
    sets: int
    reps: int
    frequency: str = "daily"
    order: int = 1
