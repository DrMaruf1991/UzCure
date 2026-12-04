"""§2 / §19 Doctor Today + §18.12 notification effectiveness.

`GET /doctor/today` is the endpoint the audit found missing: §2's six named
blocks, prioritised server-side. See `app.services.doctor_today` for why each
block is composed the way it is.

`GET /doctor/notifications/effectiveness` exposes the §18.12 metric set for
the calling doctor. It lives here rather than in `doctor_notifications.py`
because that module's router declares a dynamic
`/notifications/{notification_id}/...` family, and a static sibling route is
easier to keep unambiguous in a module of its own.
"""

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.schemas.responses import GenericEndpointResponse
from app.services.doctor_today import build_doctor_today, doctor_today_counts, reader_language
from app.services.notification_effectiveness import (
    DEFAULT_WINDOW_DAYS,
    compute_effectiveness,
)

router = APIRouter()


@router.get("/today", response_model=GenericEndpointResponse)
def get_doctor_today(
    request: Request,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> Dict[str, Any]:
    """The prioritised workday: Needs Action, Review Soon, Plan Reviews,
    Follow-ups, Messages, MyHub Brief.

    Prioritisation is decided here, not by the client. §1: "no frontend
    component should independently decide that a clinical event is urgent."
    """
    doctor_user_id = get_user_id_as_int(current_user)

    # The doctor's active-assignment scope, resolved through the shared
    # service so Today can never see a patient the rest of the app would
    # refuse them — including one whose episode has ended.
    from app.services.doctor_patient_service import get_assigned_patient_name_map

    patient_name_map: Dict[int, str] = get_assigned_patient_name_map(
        db, doctor_id=doctor_user_id, clinic_id=clinic_id
    )
    patient_ids: List[int] = list(patient_name_map.keys())

    today = build_doctor_today(
        db,
        doctor_user_id=doctor_user_id,
        clinic_id=clinic_id,
        patient_ids=patient_ids,
        lang=reader_language(db, doctor_user_id, request.headers.get("accept-language")),
    )

    # Names are attached here rather than inside the aggregator so the service
    # stays free of PHI lookups and the endpoint remains the only layer that
    # decides which patient identities this caller may see.
    for block in today["blocks"].values():
        items = block["items"] if isinstance(block, dict) else block
        for item in items:
            item["patient_name"] = patient_name_map.get(item.get("patient_id"))

    return today


class DoctorTodayCounts(BaseModel):
    needs_action: int
    review_soon: int
    plan_reviews: int
    follow_ups: int
    messages: int
    myhub_brief: int
    unacknowledged_critical: int
    needs_attention_patients: int


@router.get("/today/counts", response_model=DoctorTodayCounts)
def get_doctor_today_counts(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> Dict[str, int]:
    """Today's badges without Today's page: the same filters as COUNTs.

    One documented difference: no 20-row cap per block (see
    `doctor_today_counts`). `needs_attention_patients` is the number the
    patients list reports as `metrics.needs_attention_count`.
    """
    from app.services.doctor_patient_service import get_assigned_patient_name_map

    doctor_user_id = get_user_id_as_int(current_user)
    patient_ids = list(
        get_assigned_patient_name_map(db, doctor_id=doctor_user_id, clinic_id=clinic_id)
    )
    return doctor_today_counts(
        db, doctor_user_id=doctor_user_id, clinic_id=clinic_id, patient_ids=patient_ids
    )


@router.get("/notifications/effectiveness", response_model=GenericEndpointResponse)
def get_notification_effectiveness(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    window_days: int = Query(default=DEFAULT_WINDOW_DAYS, ge=1, le=180),
) -> Dict[str, Any]:
    """§18.12 metrics for the calling doctor's own notification stream.

    Scoped to the caller. A cross-doctor view would be a management report on
    individual clinicians' response times, which is a different product with
    different consent requirements — not something to expose as a side effect
    of adding telemetry.
    """
    return compute_effectiveness(
        db,
        user_id=get_user_id_as_int(current_user),
        window_days=window_days,
    )
