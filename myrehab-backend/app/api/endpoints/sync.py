"""
Offline-First Sync API
========================
Delta-based sync for intermittent connectivity (CIS/Central Asian markets).

Client workflow:
  1. POST /api/sync/pull — get all changes since last_version
  2. POST /api/sync/push — upload offline changes
  3. Conflict resolution: server wins for clinical data, merge for patient data
"""

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func
from pydantic import BaseModel, Field

from app.db.database import get_db
from app.api.deps import get_current_user
from app.models.sync_version import SyncVersion
from app.models.daily_task import DailyTask
from app.models.patient import Patient
from app.schemas.tasks import TaskCompleteRequest
from app.services.task_service import (
    OfflineCompletionContext,
    TaskExecutionBlocked,
    TaskSafetyEvaluationFailed,
    complete_task,
    review_unjudged_pain,
)
from app.services.feature_flags import is_enabled
from app.core.clinic_time import CLINIC_TZ

logger = logging.getLogger(__name__)
from app.schemas.responses import SyncStatusResponse, SyncPullResponse, SyncPushResponse


router = APIRouter()


class SyncPullRequest(BaseModel):
    last_version: int = Field(default=0, ge=0)
    tables: List[str] = Field(default=["daily_tasks", "rehab_plans"])
    limit: int = Field(default=200, le=1000)


class SyncPushItem(BaseModel):
    table_name: str
    record_id: Optional[int] = None
    operation: str  # INSERT, UPDATE
    data: dict
    client_timestamp: str


class SyncPushRequest(BaseModel):
    items: List[SyncPushItem]
    device_id: str


@router.post("/pull", response_model=SyncPullResponse)
def sync_pull(
    request: SyncPullRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """
    Pull changes since last_version.
    Returns delta changes ordered by version.
    """
    if not is_enabled("offline_mode", user_id=current_user.id, db=db):
        raise HTTPException(503, "Offline sync not enabled")

    changes = (
        db.query(SyncVersion)
        .filter(
            SyncVersion.version > request.last_version,
            SyncVersion.table_name.in_(request.tables),
        )
        .order_by(SyncVersion.version)
        .limit(request.limit)
        .all()
    )

    # Get current max version
    max_version = db.query(func.max(SyncVersion.version)).scalar() or 0

    return {
        "changes": [
            {
                "table": c.table_name,
                "record_id": c.record_id,
                "operation": c.operation,
                "version": c.version,
                "data_hash": c.data_hash,
                "timestamp": c.created_at.isoformat() if c.created_at else None,
            }
            for c in changes
        ],
        "current_version": max_version,
        "has_more": len(changes) >= request.limit,
    }


@router.post("/push", response_model=SyncPushResponse)
def sync_push(
    request: SyncPushRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """
    Push offline changes to server.
    Server wins for clinical data (plans, safety).
    Merge for patient-entered data (tasks, feedback).
    """
    if not is_enabled("offline_mode", user_id=current_user.id, db=db):
        raise HTTPException(503, "Offline sync not enabled")

    results = []
    accepted = 0
    rejected = 0

    for item in request.items:
        try:
            if item.table_name == "daily_tasks" and item.operation == "UPDATE":
                patient = db.query(Patient).filter(Patient.user_id == current_user.id).first()
                task = (
                    db.query(DailyTask)
                    .filter(
                        DailyTask.id == item.record_id,
                        DailyTask.patient_id == patient.id if patient is not None else False,
                    )
                    .first()
                )
                if task:
                    observed_at = datetime.fromisoformat(
                        item.client_timestamp.replace("Z", "+00:00")
                    )
                    if observed_at.tzinfo is None:
                        raise ValueError("client_timestamp must include a timezone")
                    if observed_at.astimezone(CLINIC_TZ).date() != task.scheduled_date:
                        raise TaskExecutionBlocked(
                            "Offline completion date does not match the task."
                        )

                    payload = TaskCompleteRequest.model_validate(item.data)
                    if payload.status not in {"completed", "partial"}:
                        raise TaskExecutionBlocked("Offline sync only accepts performed tasks.")
                    task = complete_task(
                        db=db,
                        task_id=task.id,
                        patient_id=patient.id,
                        completed_sets=payload.completed_sets,
                        completed_reps=payload.completed_reps,
                        completed_duration_minutes=payload.completed_duration_minutes,
                        pain_level_after=payload.pain_level_after,
                        difficulty_rating=payload.difficulty_rating,
                        patient_notes=payload.patient_notes,
                        status=payload.status,
                        offline_context=OfflineCompletionContext(
                            sync_id=f"{request.device_id}:{item.record_id}",
                            observed_at=observed_at.astimezone(timezone.utc),
                        ),
                        commit=False,
                    )

                    # Record sync version
                    max_v = db.query(func.max(SyncVersion.version)).scalar() or 0
                    db.add(
                        SyncVersion(
                            table_name="daily_tasks",
                            record_id=task.id,
                            operation="UPDATE",
                            version=max_v + 1,
                            user_id=current_user.id,
                            data_hash=hashlib.sha256(
                                json.dumps(item.data, sort_keys=True).encode()
                            ).hexdigest(),
                        )
                    )
                    db.commit()
                    review_unjudged_pain(db, task)
                    accepted += 1
                    results.append({"record_id": item.record_id, "status": "accepted"})
                else:
                    rejected += 1
                    results.append({"record_id": item.record_id, "status": "not_found"})
            else:
                # Clinical data — server wins, reject client changes
                rejected += 1
                results.append({"record_id": item.record_id, "status": "server_wins"})

        except (TaskExecutionBlocked, TaskSafetyEvaluationFailed, ValueError) as exc:
            db.rollback()
            rejected += 1
            logger.info("Sync rejected for record %s: %s", item.record_id, exc)
            results.append({"record_id": item.record_id, "status": "rejected"})
        except Exception as e:
            db.rollback()
            rejected += 1
            logger.error(f"Sync error for record {item.record_id}: {e}", exc_info=True)
            results.append(
                {
                    "record_id": item.record_id,
                    "status": "error",
                    "message": "Sync processing failed",
                }
            )

    return {
        "accepted": accepted,
        "rejected": rejected,
        "results": results,
    }


@router.get("/status", response_model=SyncStatusResponse)
def sync_status(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Get current sync version and stats."""
    max_version = db.query(func.max(SyncVersion.version)).scalar() or 0
    total_changes = db.query(SyncVersion).count()

    return {
        "current_version": max_version,
        "total_changes_tracked": total_changes,
        "offline_enabled": is_enabled("offline_mode", user_id=current_user.id, db=db),
    }
