"""
Alerts API — clinical patient alert lifecycle (Phase 10).

Phase 10 consolidated alerts into the `notifications` table (the standalone
`alerts` table was dropped in migration v981). An alert is a Notification row
with reference_type="alert_legacy"; see app/services/alert_compat.py for the
canonical shape. These endpoints are thin read/write views over that data.

Surface:
  POST   /api/alerts/                      patient raises an alert (fans out to assigned doctors)
  GET    /api/alerts/?limit&severity&type  doctor list (open only, paginated, tenant-scoped)
  GET    /api/alerts/unread-count          doctor open + unacknowledged count
  GET    /api/alerts/resolved              doctor resolved history
  GET    /api/alerts/my?include_resolved   patient's own alerts
  PUT    /api/alerts/{id}/acknowledge      doctor acknowledges
  PUT    /api/alerts/{id}/resolve          doctor resolves (auto-acknowledges)
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_clinic_id,
    get_current_user,
    get_user_id_as_int,
    require_verified_doctor,
)
from app.db.database import get_db
from app.models.notification import Notification
from app.models.patient import Patient
from app.models.user import User
from app.services import alert_compat as ac

router = APIRouter(prefix="/alerts", tags=["Alerts"])


# ════════════════════════════════════════════════════════════════════════
# SCHEMAS
# ════════════════════════════════════════════════════════════════════════


class AlertCreate(BaseModel):
    type: str
    message: str = ""
    severity: str = "normal"


class AlertItem(BaseModel):
    id: int
    patient_id: Optional[int] = None
    type: str
    severity: str
    message: str
    is_resolved: bool
    acknowledged_at: Optional[str] = None
    resolved_at: Optional[str] = None
    created_at: Optional[str] = None


class AlertListResponse(BaseModel):
    total: int
    limit: int
    items: List[AlertItem]


# ════════════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════════════


def _iso(dt) -> Optional[str]:
    return dt.isoformat() if dt else None


def _to_item(n: Notification, lang: Optional[str] = None) -> AlertItem:
    from app.services.notification_reading import reader_text
    return AlertItem(
        id=n.id,
        patient_id=ac.alert_patient_id(n),
        type=n.notification_type,
        severity=ac.alert_severity(n),
        # In the reader's language when the row is templated; a patient's own
        # words (an untemplated alert) are shown as written.
        message=reader_text(n, lang)[1],
        is_resolved=bool(n.is_resolved),
        acknowledged_at=_iso(n.acknowledged_at),
        resolved_at=_iso(n.resolved_at),
        created_at=_iso(n.created_at),
    )


def _reader_lang(db: Session, current_user, request: Request) -> str:
    from app.services.notification_reading import reader_language
    return reader_language(db, getattr(current_user, "id", None), request.headers.get("accept-language"))


def _alerts_query(db: Session):
    return db.query(Notification).filter(Notification.reference_type == ac.ALERT_REFERENCE_TYPE)


def _scoped_alert_for_action(
    db: Session, alert_id: int, clinic_id: int, doctor_user_id: int
) -> Notification:
    """Fetch an alert notification for a doctor action.

    404 if it does not exist; 403 if it exists but the doctor has no active
    assignment to its patient in the current clinic.
    """
    n = _alerts_query(db).filter(Notification.id == alert_id).first()
    if not n:
        raise HTTPException(status_code=404, detail="Alert not found")
    allowed = set(ac.doctor_patient_ids(db, clinic_id, doctor_user_id))
    if ac.alert_patient_id(n) not in allowed:
        raise HTTPException(
            status_code=403,
            detail="Not assigned to this patient in the current clinic",
        )
    return n


def _require_doctor_alert_action(current_user: User) -> None:
    """Keep clinical disposition authority separate from platform access."""
    if current_user.role != "doctor":
        raise HTTPException(
            status_code=403,
            detail="Only an assigned verified doctor can acknowledge or resolve alerts",
        )


# ════════════════════════════════════════════════════════════════════════
# PATIENT: raise an alert
# ════════════════════════════════════════════════════════════════════════


@router.post("/")
def create_alert(
    payload: AlertCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "patient":
        raise HTTPException(status_code=403, detail="Only patients can raise alerts")
    patient = db.query(Patient).filter(Patient.user_id == current_user.id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found")

    first = ac.create_alert(
        db,
        patient_id=patient.id,
        type=payload.type,
        message=payload.message or "",
        severity=payload.severity or "normal",
    )
    if first is None:
        # No active doctor — still record one detached row for audit/visibility
        # so the patient's own /my view shows it.
        first = ac.create_alert(
            db,
            patient_id=patient.id,
            type=payload.type,
            message=payload.message or "",
            severity=payload.severity or "normal",
            target_user_id=current_user.id,  # owner sees it in /my via patient_id match
        )
    return {"alert_id": first.id, "status": "created"}


# ════════════════════════════════════════════════════════════════════════
# DOCTOR: list / counts / history
# ════════════════════════════════════════════════════════════════════════


@router.get("/", response_model=AlertListResponse)
def list_alerts(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    severity: Optional[str] = Query(None),
    type: Optional[str] = Query(None),
):
    # require_verified_doctor admits doctors only; the former is_admin
    # "every clinic's alerts" branch left with it (patient_access.py).
    q = _alerts_query(db).filter(Notification.is_resolved.is_(False))
    ids = ac.doctor_patient_ids(db, clinic_id, current_user.id)
    if not ids:
        return AlertListResponse(total=0, limit=limit, items=[])
    # patient_id lives in template_params JSON — filter in Python after a
    # narrowed DB fetch (alerts volume per doctor is small).
    if type:
        q = q.filter(Notification.notification_type == type)
    rows = q.order_by(Notification.created_at.desc()).all()

    items = [_to_item(n, _reader_lang(db, current_user, request)) for n in rows]
    allowed = set(ids)
    items = [it for it in items if it.patient_id in allowed]
    if severity:
        items = [it for it in items if it.severity == severity]

    total = len(items)
    page = items[offset : offset + limit]
    return AlertListResponse(total=total, limit=limit, items=page)


@router.get("/unread-count")
def unread_count(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    q = _alerts_query(db).filter(
        Notification.is_resolved.is_(False),
        Notification.acknowledged_at.is_(None),
    )
    rows = q.all()
    allowed = set(ac.doctor_patient_ids(db, clinic_id, current_user.id))
    rows = [n for n in rows if ac.alert_patient_id(n) in allowed]
    return {"unread_count": len(rows)}


@router.get("/resolved", response_model=AlertListResponse)
def resolved_alerts(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    q = _alerts_query(db).filter(Notification.is_resolved.is_(True))
    rows = q.order_by(Notification.resolved_at.desc()).all()
    items = [_to_item(n, _reader_lang(db, current_user, request)) for n in rows]
    allowed = set(ac.doctor_patient_ids(db, clinic_id, current_user.id))
    items = [it for it in items if it.patient_id in allowed]
    total = len(items)
    return AlertListResponse(total=total, limit=limit, items=items[offset : offset + limit])


# ════════════════════════════════════════════════════════════════════════
# PATIENT: own alerts
# ════════════════════════════════════════════════════════════════════════


@router.get("/my", response_model=AlertListResponse)
def my_alerts(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    include_resolved: bool = Query(False),
):
    if current_user.role != "patient":
        raise HTTPException(status_code=403, detail="Patients only")
    patient = db.query(Patient).filter(Patient.user_id == current_user.id).first()
    if not patient:
        return AlertListResponse(total=0, limit=limit, items=[])

    rows = _alerts_query(db).order_by(Notification.created_at.desc()).all()
    mine = [n for n in rows if ac.alert_patient_id(n) == patient.id]
    # Collapse fan-out siblings (same logical alert delivered to multiple
    # doctors) by their shared alert_group so the patient sees one row each.
    seen = set()
    deduped_rows = []
    for n in mine:
        g = ac.alert_group(n)
        if g in seen:
            continue
        seen.add(g)
        deduped_rows.append(n)
    items = [_to_item(n, _reader_lang(db, current_user, request)) for n in deduped_rows]
    if not include_resolved:
        items = [it for it in items if not it.is_resolved]
    total = len(items)
    return AlertListResponse(total=total, limit=limit, items=items[offset : offset + limit])


# ════════════════════════════════════════════════════════════════════════
# DOCTOR: acknowledge / resolve
# ════════════════════════════════════════════════════════════════════════


@router.put("/{alert_id}/acknowledge")
def acknowledge_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    _require_doctor_alert_action(current_user)
    user_id = get_user_id_as_int(current_user)
    n = _scoped_alert_for_action(db, alert_id, clinic_id, user_id)
    ac.acknowledge(n, user_id)
    db.commit()
    return {"status": "acknowledged", "alert_id": n.id}


@router.put("/{alert_id}/resolve")
def resolve_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    _require_doctor_alert_action(current_user)
    user_id = get_user_id_as_int(current_user)
    n = _scoped_alert_for_action(db, alert_id, clinic_id, user_id)
    ac.resolve(n, user_id)
    db.commit()
    return {"status": "resolved", "alert_id": n.id}
