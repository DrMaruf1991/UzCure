"""Doctor Audit: the work a doctor did and the money attributed to them.

`app/bootstrap/mobile_routes.py` mounts the two reads on the mobile API; the
CSV exports are web-only.
Spec: docs/superpowers/specs/2026-09-23-doctor-audit-page-design.md
"""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any, Iterable, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.services.admin_audit import record_phi_read
from app.services.doctor_audit_service import (
    DayRange,
    RangeError,
    activity_items,
    activity_summary,
    doctor_finance,
    paginate,
    resolve_range,
)

router = APIRouter()

_ACTIVITY_COLUMNS = ["at", "event", "status", "patient_id", "patient_name", "source_table", "source_id"]
_PERIOD_COLUMNS = ["from", "to", "new_patients", "paying_patients", "brought_in", "earned", "reversed", "closing_balance"]
_LEDGER_COLUMNS = [
    "recorded_at", "patient_id", "patient_name", "event_type", "plan_type", "period_start", "period_end",
    "gross_subscription_amount", "net_eligible_subscription_revenue", "allocated_patient_revenue", "reward_rate",
    "calculated_reward_amount", "currency", "eligibility_status", "payout_status", "excluded_reason",
]


def _range(start: Optional[date], end: Optional[date]) -> DayRange:
    try:
        return resolve_range(start, end)
    except RangeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# Text a patient typed themselves (their name). A leading = + - @ would run as a
# formula when a doctor opens the file in a spreadsheet; money columns are not
# listed, because a refund's "-9.90" is a number and must stay one.
_FREE_TEXT = frozenset({"patient_name"})
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _cell(column: str, value: Any) -> Any:
    if value is None:
        return ""
    if column in _FREE_TEXT and isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def _csv(filename: str, columns: list[str], rows: Iterable[dict[str, Any]]) -> Response:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(columns)
    writer.writerows([_cell(c, row.get(c)) for c in columns] for row in rows)
    return Response(
        # The BOM is what makes Excel on Windows read UTF-8; without it every Cyrillic name is garbled.
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _log_export(db: Session, request: Request, current_user, patient_ids: set[int]) -> None:
    # A file that names patients is a PHI read of each; one row per patient keeps "who read patient X" answerable.
    for patient_id in sorted(patient_ids):
        record_phi_read(db, actor=current_user, patient_id=patient_id, resource="doctor_audit_export", request=request)


def _patient_fields(item: dict[str, Any]) -> dict[str, Any]:
    patient = item.get("patient") or {}
    return {"patient_id": patient.get("id"), "patient_name": patient.get("name")}


@router.get("/audit/activity")
def get_doctor_audit_activity(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    start: Optional[date] = Query(default=None, alias="from"),
    end: Optional[date] = Query(default=None, alias="to"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
):
    doctor_id = get_user_id_as_int(current_user)
    rng = _range(start, end)
    items = activity_items(db, doctor_id=doctor_id, clinic_id=clinic_id, rng=rng)
    return {
        "range": rng.as_json(),
        "summary": activity_summary(db, items, doctor_id=doctor_id, clinic_id=clinic_id),
        **paginate(items, page, limit),
    }


@router.get("/audit/activity/export.csv")
def export_doctor_audit_activity(
    request: Request,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    start: Optional[date] = Query(default=None, alias="from"),
    end: Optional[date] = Query(default=None, alias="to"),
):
    items = activity_items(db, doctor_id=get_user_id_as_int(current_user), clinic_id=clinic_id, rng=_range(start, end))
    _log_export(db, request, current_user, {i["patient"]["id"] for i in items if i["patient"]})
    rows = (
        {**i, **_patient_fields(i), "at": i["at"].isoformat(), "source_table": i["source"]["table"],
         "source_id": i["source"]["id"]}
        for i in items
    )
    return _csv("doctor-activity.csv", _ACTIVITY_COLUMNS, rows)


@router.get("/audit/finance")
def get_doctor_audit_finance(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    start: Optional[date] = Query(default=None, alias="from"),
    end: Optional[date] = Query(default=None, alias="to"),
    period: Literal["daily", "weekly"] = Query(default="daily"),
    currency: Optional[str] = Query(default=None, max_length=8),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
):
    return doctor_finance(
        db, doctor_id=get_user_id_as_int(current_user), clinic_id=clinic_id, rng=_range(start, end),
        period=period, currency=currency, page=page, limit=limit,
    )


@router.get("/audit/finance/export.csv")
def export_doctor_audit_finance(
    request: Request,
    kind: Literal["periods", "ledger"] = Query(...),
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    start: Optional[date] = Query(default=None, alias="from"),
    end: Optional[date] = Query(default=None, alias="to"),
    period: Literal["daily", "weekly"] = Query(default="daily"),
    currency: Optional[str] = Query(default=None, max_length=8),
):
    report = doctor_finance(
        db, doctor_id=get_user_id_as_int(current_user), clinic_id=clinic_id, rng=_range(start, end),
        period=period, currency=currency, page=1, limit=1_000_000,
    )
    if kind == "periods":
        return _csv(f"doctor-finance-{report['period']}.csv", _PERIOD_COLUMNS, report["periods"])
    items = report["ledger"]["items"]
    _log_export(db, request, current_user, {i["patient"]["id"] for i in items})
    return _csv("doctor-ledger.csv", _LEDGER_COLUMNS, ({**i, **_patient_fields(i)} for i in items))
