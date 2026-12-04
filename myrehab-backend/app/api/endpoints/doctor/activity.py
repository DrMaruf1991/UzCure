"""
Doctor Activity Feed Endpoints
==============================
Unified, doctor-readable timeline combining AI audit, patient alerts,
missed medications, teleconsult, and MDT meetings.

Scope:
  * Doctor sees own actions (doctor_id == me) and events from attached
    patients (DoctorPatient.status == 'active' in current clinic).
  * Patient names joined for authorized display only — never logged.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.services.doctor_activity_feed import (
    ActivityFeedResponse,
    ActivityKind,
    DoctorActivityFeedService,
)

router = APIRouter()


_ALLOWED_KINDS = {
    "ai_audit",
    "patient_alert",
    "missed_medication",
    "teleconsult",
    "mdt_meeting",
}


def _parse_kinds(raw: Optional[List[str]]) -> Optional[List[ActivityKind]]:
    if not raw:
        return None
    kinds: List[ActivityKind] = []
    for entry in raw:
        for token in entry.split(","):
            token = token.strip()
            if token in _ALLOWED_KINDS:
                kinds.append(token)  # type: ignore[arg-type]
    return kinds or None


@router.get("/activity-feed", response_model=ActivityFeedResponse)
def get_doctor_activity_feed(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    date_from: Optional[datetime] = Query(default=None),
    date_to: Optional[datetime] = Query(default=None),
    kinds: Optional[List[str]] = Query(default=None),
) -> ActivityFeedResponse:
    doctor_id = get_user_id_as_int(current_user)
    service = DoctorActivityFeedService(db=db, doctor_id=doctor_id, clinic_id=clinic_id)
    return service.get_feed(
        date_from=date_from,
        date_to=date_to,
        kinds=_parse_kinds(kinds),
        page=page,
        limit=limit,
    )


@router.get("/activity-feed/export.csv")
def export_doctor_activity_feed_csv(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    date_from: Optional[datetime] = Query(default=None),
    date_to: Optional[datetime] = Query(default=None),
    kinds: Optional[List[str]] = Query(default=None),
):
    doctor_id = get_user_id_as_int(current_user)
    service = DoctorActivityFeedService(db=db, doctor_id=doctor_id, clinic_id=clinic_id)
    rows = service.export_csv_rows(date_from=date_from, date_to=date_to, kinds=_parse_kinds(kinds))

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "timestamp",
            "kind",
            "sub_kind",
            "severity",
            "patient_id",
            "patient_name",
            "reference_id",
            "data",
        ]
    )
    for row in rows:
        writer.writerow(row)

    filename = f"activity-feed-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')}.csv"
    return Response(
        content=buf.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
