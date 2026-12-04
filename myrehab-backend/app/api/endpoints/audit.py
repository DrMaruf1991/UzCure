"""
AI Audit Trail Endpoints
========================
FDA 21 CFR Part 11 compliant audit trail access.
Provides read-only access to AI decision logs for regulatory audits.
"""

import json
from datetime import datetime, date, timezone
from typing import Any, Dict, Optional, List
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from sqlalchemy import func

from app.db.database import get_db
from app.api.deps import require_roles
from app.models.ai_audit_log import AIAuditLog
from app.services.audit_service import audit_service
from app.core.messages import get_message, MessageKey
from app.schemas.responses import AuditReviewResponse


router = APIRouter(tags=["Audit Trail"])


class AuditLogResponse(BaseModel):
    audit_id: str
    timestamp: datetime
    action_type: str
    patient_id: Optional[int] = None
    doctor_id: Optional[int] = None
    model_name: Optional[str] = None
    engine_version: Optional[str] = None
    status: str
    requires_review: bool
    latency_seconds: Optional[float] = None

    model_config = ConfigDict(from_attributes=True)


class AuditLogDetailResponse(AuditLogResponse):
    input_summary: Optional[str] = None
    output_summary: Optional[str] = None
    safety_flags: Optional[List[str]] = None
    error_message: Optional[str] = None
    reviewed_by_id: Optional[int] = None
    reviewed_at: Optional[datetime] = None


class AuditStatsResponse(BaseModel):
    total_logs: int
    logs_today: int
    logs_requiring_review: int
    success_rate: float
    avg_latency_seconds: float
    action_type_breakdown: dict


class AuditLogListResponse(BaseModel):
    logs: List[AuditLogResponse]
    total: int
    page: int
    limit: int
    total_pages: int


class AuditExportFiltersResponse(BaseModel):
    patient_id: Optional[int] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None


class AuditExportResponse(BaseModel):
    """Response envelope for GET /audit/export."""

    export_date: str
    filters: AuditExportFiltersResponse
    total_records: int
    data: List[Dict[str, Any]] = Field(default_factory=list)


def _user_id(current_user) -> int:
    return int(current_user.id if not isinstance(current_user, dict) else current_user["id"])


def _is_doctor(current_user) -> bool:
    role = (
        current_user.get("role")
        if isinstance(current_user, dict)
        else getattr(current_user, "role", None)
    )
    return role == "doctor"


@router.get("/logs", response_model=AuditLogListResponse)
def get_audit_logs(
    page: int = 1,
    limit: int = 100,
    patient_id: Optional[int] = None,
    doctor_id: Optional[int] = None,
    action_type: Optional[str] = None,
    status: Optional[str] = None,
    requires_review: Optional[bool] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(["doctor", "admin"])),
):
    """Get audit logs with optional filters.

    Doctors are scoped to their own audit actions (`doctor_id == current_user.id`);
    admins see all clinic activity. Date range (`date_from` / `date_to`) trims the
    `timestamp` window — both are inclusive and timezone-aware.
    """
    user_role = current_user.role
    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])

    safe_page = max(1, page)
    safe_limit = max(1, min(limit, 1000))
    if user_role == "doctor":
        doctor_id = user_id

    query = db.query(AIAuditLog)
    if patient_id is not None:
        query = query.filter(AIAuditLog.patient_id == patient_id)
    if doctor_id is not None:
        query = query.filter(AIAuditLog.doctor_id == doctor_id)
    if action_type is not None:
        query = query.filter(AIAuditLog.action_type == action_type)
    if status is not None:
        query = query.filter(AIAuditLog.status == status)
    if requires_review is not None:
        # requires_review is stored as String(10) ("true"/"false") for legacy reasons
        query = query.filter(AIAuditLog.requires_review == ("true" if requires_review else "false"))
    if date_from is not None:
        query = query.filter(AIAuditLog.timestamp >= date_from)
    if date_to is not None:
        query = query.filter(AIAuditLog.timestamp <= date_to)

    total = query.count()
    logs = (
        query.order_by(AIAuditLog.timestamp.desc())
        .offset((safe_page - 1) * safe_limit)
        .limit(safe_limit)
        .all()
    )

    payload = [
        AuditLogResponse(
            audit_id=log.audit_id,
            timestamp=log.timestamp,
            action_type=log.action_type,
            patient_id=log.patient_id,
            doctor_id=log.doctor_id,
            model_name=log.model_name,
            engine_version=log.engine_version,
            status=log.status,
            requires_review=log.requires_review == "true",
            latency_seconds=log.latency_seconds,
        )
        for log in logs
    ]
    total_pages = ((total - 1) // safe_limit + 1) if total > 0 else 0
    return AuditLogListResponse(
        logs=payload,
        total=total,
        page=safe_page,
        limit=safe_limit,
        total_pages=total_pages,
    )


@router.get("/logs/export.csv")
def export_audit_logs_csv(
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    action_type: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(["doctor", "admin"])),
):
    """Doctor-scoped CSV export of own activity log.

    Doctors get only their `doctor_id == current_user.id` rows; admins get
    everything. Filter mirrors `/logs`. Route MUST be declared before the
    `/logs/{audit_id}` matcher or FastAPI treats `export.csv` as an audit id.
    """
    import csv
    import io
    from fastapi.responses import Response

    user_role = current_user.role
    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])

    query = db.query(AIAuditLog)
    if user_role == "doctor":
        query = query.filter(AIAuditLog.doctor_id == user_id)
    if date_from is not None:
        query = query.filter(AIAuditLog.timestamp >= date_from)
    if date_to is not None:
        query = query.filter(AIAuditLog.timestamp <= date_to)
    if action_type is not None:
        query = query.filter(AIAuditLog.action_type == action_type)
    if status is not None:
        query = query.filter(AIAuditLog.status == status)

    rows = query.order_by(AIAuditLog.timestamp.desc()).limit(10_000).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "timestamp",
            "audit_id",
            "action_type",
            "patient_id",
            "doctor_id",
            "status",
            "requires_review",
            "latency_seconds",
            "model_name",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r.timestamp.isoformat() if r.timestamp else "",
                r.audit_id,
                r.action_type or "",
                r.patient_id if r.patient_id is not None else "",
                r.doctor_id if r.doctor_id is not None else "",
                r.status or "",
                r.requires_review or "",
                r.latency_seconds if r.latency_seconds is not None else "",
                r.model_name or "",
            ]
        )

    csv_bytes = buf.getvalue().encode("utf-8")
    filename = f"activity-history-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/logs/{audit_id}", response_model=AuditLogDetailResponse)
def get_audit_log_detail(
    audit_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(["doctor", "admin"])),
):
    """Get detailed audit log entry.

    Scoped the same way `get_audit_logs` scopes its list. It was not: the list
    filters `AIAuditLog.doctor_id == user_id` for a doctor, and this handler
    looked up by `audit_id` alone — so any doctor could read any other
    clinician's audit row, including `input_summary` / `output_summary`, which
    carry the clinical text of a plan generated for a patient they have no
    relationship with. Audit ids are opaque, but "hard to guess" is not a
    tenancy boundary, and the list endpoint hands them out.
    """
    query = db.query(AIAuditLog).filter(AIAuditLog.audit_id == audit_id)
    if _is_doctor(current_user):
        query = query.filter(AIAuditLog.doctor_id == _user_id(current_user))
    log = query.first()

    if not log:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.AUDIT_LOG_NOT_FOUND))

    return AuditLogDetailResponse(
        audit_id=log.audit_id,
        timestamp=log.timestamp,
        action_type=log.action_type,
        patient_id=log.patient_id,
        doctor_id=log.doctor_id,
        model_name=log.model_name,
        engine_version=log.engine_version,
        status=log.status,
        requires_review=log.requires_review == "true",
        latency_seconds=log.latency_seconds,
        input_summary=log.input_summary,
        output_summary=log.output_summary,
        safety_flags=log.safety_flags,
        error_message=log.error_message,
        reviewed_by_id=log.reviewed_by_id,
        reviewed_at=log.reviewed_at,
    )


@router.post("/logs/{audit_id}/review", response_model=AuditReviewResponse)
def mark_audit_log_reviewed(
    audit_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(["doctor", "admin"])),
):
    """Mark an audit log as reviewed.

    Same tenancy gap as the detail read above, and worse: this one WRITES.
    A doctor could stamp `reviewed_by_id` on another clinician's audit row,
    which is a regulatory record of who checked what.
    """
    user_id = _user_id(current_user)

    if _is_doctor(current_user):
        owned = (
            db.query(AIAuditLog.id)
            .filter(AIAuditLog.audit_id == audit_id, AIAuditLog.doctor_id == user_id)
            .first()
        )
        if not owned:
            raise HTTPException(status_code=404, detail=get_message(MessageKey.AUDIT_LOG_NOT_FOUND))

    log = audit_service.mark_reviewed(db, audit_id, user_id)

    if not log:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.AUDIT_LOG_NOT_FOUND))

    return {
        "status": "reviewed",
        "audit_id": audit_id,
        "reviewed_by": user_id,
        "reviewed_at": log.reviewed_at.isoformat(),
    }  # Q1-FIX: added audit_id for AuditReviewResponse


@router.get("/export", response_model=AuditExportResponse)
def export_audit_logs(
    patient_id: Optional[int] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    """
    Export audit logs as JSON for regulatory audit.

    Admin only — provides full export for FDA/CE audits.

    Returns an envelope with ``export_date``, ``filters``, ``total_records``,
    and ``data`` (a list of audit log dicts). Previously typed as
    ``StatusResponse`` which silently stripped every useful field and left
    callers with an empty payload; see BUG-LOGS-EXPORT.
    """
    json_export = audit_service.export_for_audit(
        db=db,
        patient_id=patient_id,
        start_date=start_date,
        end_date=end_date,
    )

    # `export_for_audit` returns a JSON string — decode it so the envelope
    # actually contains structured records rather than a blob-as-string.
    try:
        records = json.loads(json_export) if json_export else []
    except (TypeError, ValueError):
        records = []

    return AuditExportResponse(
        export_date=datetime.now(timezone.utc).isoformat(),
        filters=AuditExportFiltersResponse(
            patient_id=patient_id,
            start_date=start_date.isoformat() if start_date else None,
            end_date=end_date.isoformat() if end_date else None,
        ),
        total_records=len(records),
        data=records,
    )


@router.get("/stats", response_model=AuditStatsResponse)
def get_audit_stats(db: Session = Depends(get_db), current_user=Depends(require_roles(["admin"]))):
    """Get audit statistics for dashboard."""
    today = date.today()

    total_logs = db.query(AIAuditLog).count()
    logs_today = db.query(AIAuditLog).filter(func.date(AIAuditLog.timestamp) == today).count()
    logs_requiring_review = (
        db.query(AIAuditLog)
        .filter(AIAuditLog.requires_review == "true", AIAuditLog.reviewed_at.is_(None))
        .count()
    )

    successful = db.query(AIAuditLog).filter(AIAuditLog.status == "completed").count()
    success_rate = (successful / max(total_logs, 1)) * 100

    avg_latency = db.query(func.avg(AIAuditLog.latency_seconds)).scalar() or 0

    action_counts = (
        db.query(AIAuditLog.action_type, func.count(AIAuditLog.id))
        .group_by(AIAuditLog.action_type)
        .all()
    )

    action_breakdown = {action: count for action, count in action_counts}

    return AuditStatsResponse(
        total_logs=total_logs,
        logs_today=logs_today,
        logs_requiring_review=logs_requiring_review,
        success_rate=round(success_rate, 2),
        avg_latency_seconds=round(float(avg_latency), 3),
        action_type_breakdown=action_breakdown,
    )
