"""Baseline Assessment Schemas"""

from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, ConfigDict, Field


class BaselineCreate(BaseModel):
    patient_id: int
    primary_diagnosis: str
    diagnosis_icd10: Optional[str] = None
    functional_level: str
    mobility_status: Optional[str] = None
    baseline_pain: Optional[int] = Field(None, ge=0, le=10)
    red_flags: Dict[str, bool] = Field(default_factory=dict)
    comorbidities: Optional[List[str]] = None
    medications: Optional[List[Dict[str, Any]]] = None
    safety_thresholds: Optional[Dict[str, Any]] = None
    patient_goals: Optional[str] = None
    clinical_goals: Optional[str] = None
    # Extended assessment fields
    modified_rankin_scale: Optional[int] = Field(default=None, ge=0, le=6)  # HIGH-03 FIX
    modified_ashworth_scale: Optional[Dict[str, int]] = None
    barthel_index: Optional[int] = Field(default=None, ge=0, le=100)  # HIGH-03 FIX
    borg_dyspnea_baseline: Optional[int] = Field(default=None, ge=0, le=10)  # HIGH-03 FIX
    sitting_balance_seconds: Optional[int] = None
    standing_balance_seconds: Optional[int] = None
    transfer_level: Optional[str] = None
    walking_distance_meters: Optional[int] = None
    walking_aid: Optional[str] = None
    bladder_status: Optional[str] = None
    stroke_specific: Optional[Dict[str, Any]] = None
    cardiac_specific: Optional[Dict[str, Any]] = None


class BaselineResponse(BaseModel):
    id: int
    patient_id: int
    primary_diagnosis: str
    functional_level: str
    has_red_flags: bool
    is_complete: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
