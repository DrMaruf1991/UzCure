"""Mobile-only daily plan for the merged Today/My Plan screen."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_user_id_as_int, require_patient
from app.core.messages import MessageKey, get_message
from app.db.database import get_db
from app.models.patient import Patient
from app.schemas.dashboard import DashboardWindowResponse
from app.services.plan_slicer import PlanSlicer

router = APIRouter()


class MobileDailyPlanResponse(DashboardWindowResponse):
    pause_reason: str | None = None
    timezone: str
    server_local_time: str
    next_day_visible: bool
    days: list[dict[str, Any]] = Field(default_factory=list)


@router.get(
    "/daily-plan",
    response_model=MobileDailyPlanResponse,
    summary="Get the mobile daily plan",
    description=(
        "Returns today only before 20:00 Asia/Tashkent, today plus tomorrow from "
        "20:00, and tomorrow only from 23:59. Previous and later days are never returned."
    ),
)
def get_mobile_daily_plan(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = get_user_id_as_int(token_data)
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    return PlanSlicer(db).get_mobile_daily_plan(patient.id)
