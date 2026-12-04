"""
Adaptive Plan Modification API
================================
Evaluates patient signals and returns plan adjustment recommendations.

Routes:
  POST /api/v1/adaptive/evaluate  - run full adaptive evaluation
  GET  /api/v1/adaptive/thresholds/{body_system}  - get specialty thresholds

Security:
  C-01 FIX: All routes require verified doctor authentication.
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from typing import Dict, List, Optional, Any

from app.schemas.responses import GenericEndpointResponse
from app.api.deps import require_verified_doctor
from app.models.user import User

router = APIRouter(prefix="/adaptive", tags=["Adaptive Plan Modification"])


class DailyLogEntry(BaseModel):
    pain_score: Optional[int] = Field(None, ge=0, le=10)  # NRS 0-10
    fatigue: Optional[int] = Field(None, ge=0, le=10)  # 0-10 scale
    rpe: Optional[int] = Field(None, ge=6, le=20)  # Borg RPE 6-20
    mood: Optional[int] = Field(None, ge=0, le=10)  # 0-10 scale
    compliance: Optional[bool] = None
    exercises_completed: Optional[bool] = None
    flare_type: Optional[str] = None
    date: Optional[str] = None


class MonitoringSession(BaseModel):
    avg_form_score: Optional[float] = None
    max_rom_achieved: Optional[float] = None
    reps_completed: Optional[int] = None


class EvaluateRequest(BaseModel):
    body_system: str = "GENERAL"
    daily_logs: List[DailyLogEntry] = []
    monitoring_sessions: List[MonitoringSession] = []
    current_prescription: Optional[Dict[str, Any]] = None
    baseline_scores: Optional[Dict[str, float]] = None
    latest_scores: Optional[Dict[str, float]] = None
    regression_count: int = 0


@router.post("/evaluate", response_model=GenericEndpointResponse)
def evaluate_adaptive(
    req: EvaluateRequest,
    current_user: User = Depends(require_verified_doctor()),
):
    """Fail closed until evaluation uses a persisted clinician-approved policy."""
    return {
        "decision": None,
        "new_prescription": None,
        "clinical_alert": None,
        "status": "clinician_policy_required",
    }


@router.get("/thresholds/{body_system}", response_model=GenericEndpointResponse)
def get_thresholds(
    body_system: str,
    current_user: User = Depends(require_verified_doctor()),
):
    """Do not publish application-owned clinical thresholds."""
    return {
        "body_system": body_system,
        "thresholds": None,
        "status": "clinician_policy_required",
    }
