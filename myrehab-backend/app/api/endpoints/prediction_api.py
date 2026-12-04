"""
Outcome Prediction API
=======================
Routes:
  POST /api/v1/prediction/outcomes  - full prediction suite
  POST /api/v1/prediction/fall-risk  - fall risk only
  POST /api/v1/prediction/condition-specific  - condition-specific model

Security:
  C-01 FIX: All routes require verified doctor authentication.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Dict, Any
import logging

from app.services.rehab.outcome_prediction import OutcomePredictionEngine
from app.schemas.responses import GenericEndpointResponse
from app.api.deps import require_verified_doctor
from app.models.user import User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/prediction", tags=["Outcome Prediction"])

_engine = OutcomePredictionEngine()


class PredictionRequest(BaseModel):
    body_system: str = "GENERAL"
    patient_data: Dict[str, Any] = {}


@router.post("/outcomes", response_model=GenericEndpointResponse)
def predict_outcomes(
    req: PredictionRequest,
    current_user: User = Depends(require_verified_doctor()),
):
    """Run all prediction models for a patient."""
    try:
        return _engine.predict_all(body_system=req.body_system, patient_data=req.patient_data)
    except Exception as e:
        logger.error(f"[Prediction] Error: {e}")
        raise HTTPException(500, "Prediction service error")  # P2-10: sanitized


@router.post("/fall-risk", response_model=GenericEndpointResponse)
def predict_fall_risk(
    req: PredictionRequest,
    current_user: User = Depends(require_verified_doctor()),
):
    """Fall risk prediction only."""
    return _engine.predict_fall_risk(req.patient_data)


@router.post("/condition-specific", response_model=GenericEndpointResponse)
def predict_condition(
    req: PredictionRequest,
    current_user: User = Depends(require_verified_doctor()),
):
    """Condition-specific outcome prediction."""
    return _engine.predict_condition_specific(req.body_system, req.patient_data)
