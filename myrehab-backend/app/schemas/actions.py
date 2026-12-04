"""Doctor Actions Schemas"""

from datetime import datetime
from typing import Optional, Dict, Any
from pydantic import BaseModel, ConfigDict


class ContinueActionCreate(BaseModel):
    patient_id: int
    plan_id: int
    rationale: str
    notify_patient: bool = True


# Alias for endpoint compatibility
ContinueAction = ContinueActionCreate


class ModifyActionCreate(BaseModel):
    patient_id: int
    plan_id: int
    rationale: str
    changes: Dict[str, Any]
    changes_summary: str
    notify_patient: bool = True


# Alias for endpoint compatibility
ModifyAction = ModifyActionCreate


class PauseActionCreate(BaseModel):
    patient_id: int
    plan_id: int
    rationale: str
    pause_reason: str
    expected_resume_date: Optional[datetime] = None
    notify_patient: bool = True


# Alias for endpoint compatibility
PauseAction = PauseActionCreate


class ActionResponse(BaseModel):
    id: int
    action_type: str
    patient_id: int
    rationale: str
    patient_notified: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
