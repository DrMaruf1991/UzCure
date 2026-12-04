"""
Discharge Planning API
=======================
Routes:
  POST /api/v1/discharge/plan  - generate discharge plan
  GET  /api/v1/discharge/readiness/{body_system}  - readiness criteria
  GET  /api/v1/discharge/dme/{body_system}  - DME recommendations

Security:
  C-01 FIX: All routes require verified doctor authentication.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import List, Optional
import logging

from app.services.rehab.discharge_planning import DischargePlanningService
from app.schemas.responses import GenericEndpointResponse
from app.api.deps import require_verified_doctor
from app.models.user import User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/discharge", tags=["Discharge Planning"])

_svc = DischargePlanningService()


class DischargePlanRequest(BaseModel):
    body_system: str = "GENERAL"
    setting: str = "inpatient"
    discharge_to: str = "home_with_outpatient"
    clinical_flags: List[str] = []
    patient_age: Optional[int] = None
    language: str = "en"


@router.post("/plan", response_model=GenericEndpointResponse)
def generate_discharge_plan(
    req: DischargePlanRequest,
    current_user: User = Depends(require_verified_doctor()),
):
    """Withhold generation until approved patient-specific inputs are connected."""
    try:
        return _svc.generate_discharge_plan(
            body_system=req.body_system,
            setting=req.setting,
            discharge_to=req.discharge_to,
            clinical_flags=req.clinical_flags,
            patient_age=req.patient_age,
            language=req.language,
        )
    except Exception as e:
        logger.error(f"[Discharge] Error: {e}")
        raise HTTPException(500, "Internal processing error")  # P2-10: sanitized


@router.get("/readiness/{body_system}", response_model=GenericEndpointResponse)
def get_readiness_criteria(
    body_system: str,
    current_user: User = Depends(require_verified_doctor()),
):
    """Return no criteria unless they come from approved patient inputs."""
    from app.services.rehab.discharge_planning import READINESS_CRITERIA, _READINESS_ALIASES

    resolved = _READINESS_ALIASES.get(body_system, body_system)
    criteria = READINESS_CRITERIA.get(resolved)
    if not criteria:
        return {
            "body_system": body_system,
            "criteria": _svc._default_readiness(),
            **_svc._withheld("readiness_criteria"),
        }
    return {"body_system": body_system, "resolved": resolved, "criteria": criteria}


@router.get("/dme/{body_system}", response_model=GenericEndpointResponse)
def get_dme_recommendations(
    body_system: str,
    current_user: User = Depends(require_verified_doctor()),
):
    """Return no equipment recommendations without approved patient inputs."""
    from app.services.rehab.discharge_planning import DME_BY_CONDITION, _DME_ALIASES

    resolved = _DME_ALIASES.get(body_system, body_system)
    items = DME_BY_CONDITION.get(resolved, [])
    return {
        "body_system": body_system,
        "resolved": resolved,
        "dme_items": items,
        "total": len(items),
        **_svc._withheld("dme_recommendations"),
    }
