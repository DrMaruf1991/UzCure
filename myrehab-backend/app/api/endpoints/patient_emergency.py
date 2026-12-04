"""Patient emergency alert endpoint — fires tier 1 push to assigned doctor.

POST /api/patient/emergency-alert
  body: { type: "panic" | "fall" | "chest_pain" | "other", note?: str }

Triggers `patient_emergency` notification routed at tier 1 (critical):
  - immediate push + in-app + alert table
  - bypasses doctor quiet hours
"""

from __future__ import annotations

from typing import Optional, Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_patient, get_current_clinic_id
from app.core.db_thread import db_in_thread
from app.db.database import get_db
from app.models.patient import Patient
from app.services.notification_router import notify_async

router = APIRouter()


class EmergencyAlertRequest(BaseModel):
    type: Literal["panic", "fall", "chest_pain", "breathing", "other"]
    note: Optional[str] = Field(default=None, max_length=500)


class EmergencyAlertResponse(BaseModel):
    status: str
    delivered_to_doctor: bool


_TYPE_LABELS = {
    "panic": "Tez yordam tugmasi bosildi",
    "fall": "Yiqilish qayd etildi",
    "chest_pain": "Ko'krak og'rig'i",
    "breathing": "Nafas olishda qiyinchilik",
    "other": "Shoshilinch yordam so'raldi",
}


@router.post(
    "/emergency-alert",
    response_model=EmergencyAlertResponse,
    status_code=200,
    summary="Patient emergency alert — fires tier 1 push to assigned doctor",
)
async def patient_emergency_alert(
    payload: EmergencyAlertRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    _patient_role: None = Depends(require_patient),
    clinic_id: int = Depends(get_current_clinic_id),
) -> EmergencyAlertResponse:
    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])

    def _patient_and_name():
        patient = (
            db.query(Patient)
            .filter(
                Patient.user_id == user_id,
                Patient.clinic_id == clinic_id,
            )
            .first()
        )
        if not patient:
            raise HTTPException(status_code=404, detail="Patient profile not found")

        # Resolve patient_name for the consolidated patient_emergency template.
        try:
            from app.models.user import User as _U

            _u = db.query(_U).filter(_U.id == patient.user_id).first()
            _pname = getattr(_u, "full_name", None) or f"Patient #{patient.id}"
        except Exception:
            _pname = f"Patient #{patient.id}"
        return patient, _pname

    patient, _pname = await db_in_thread(_patient_and_name)

    route_result = await notify_async(
        db,
        "patient_emergency",
        patient_id=patient.id,
        template_key="patient_emergency",
        template_params={
            "patient_id": patient.id,
            "patient_name": _pname,
            "emergency_type": payload.type,
        },
        severity="critical",
        reference_type="patient",
        reference_id=patient.id,
    )

    delivered = bool(route_result.get("channels_succeeded"))
    return EmergencyAlertResponse(status="received", delivered_to_doctor=delivered)
