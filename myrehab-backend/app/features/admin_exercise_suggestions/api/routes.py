"""Admin AI-suggested-exercise review queue (Stage J Step 154).

When plan generation invents an exercise not in the registry, it is logged to
`ai_suggested_exercises` for admin review. These endpoints let an admin list and
review (approve/reject/promote) those suggestions.

Auth: `require_admin()`.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.db.database import get_db
from app.services.admin_audit import record_admin_action
from app.features.admin_exercise_suggestions.api.schemas import (
    AiSuggestedExerciseRow,
    AiSuggestedListResponse,
    AiSuggestedReviewRequest,
)

logger = logging.getLogger(__name__)
router = APIRouter()  # mounted at /api/admin/exercise-suggestions


@router.get("", response_model=AiSuggestedListResponse)
def list_exercise_suggestions(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _: object = Depends(require_admin()),
    db: Session = Depends(get_db),
) -> AiSuggestedListResponse:
    where = ""
    params: dict = {"lim": limit, "off": offset}
    if status_filter:
        where = "WHERE status = :st"
        params["st"] = status_filter

    total = db.execute(
        text(f"SELECT COUNT(*) FROM ai_suggested_exercises {where}"), params
    ).scalar_one()
    rows = db.execute(
        text(
            f"""
            SELECT id, name, condition, doctor_id, clinic_id, plan_job_id,
                   status, promoted_to_exercise_id, created_at, reviewed_at,
                   admin_note
              FROM ai_suggested_exercises
              {where}
             ORDER BY created_at DESC
             LIMIT :lim OFFSET :off
            """
        ),
        params,
    ).fetchall()

    return AiSuggestedListResponse(
        total=total,
        items=[
            AiSuggestedExerciseRow(
                id=r.id,
                name=r.name,
                condition=r.condition,
                doctor_id=r.doctor_id,
                clinic_id=r.clinic_id,
                plan_job_id=r.plan_job_id,
                status=r.status,
                promoted_to_exercise_id=r.promoted_to_exercise_id,
                created_at=r.created_at.isoformat() if r.created_at else "",
                reviewed_at=r.reviewed_at.isoformat() if r.reviewed_at else None,
                admin_note=r.admin_note,
            )
            for r in rows
        ],
    )


@router.patch(
    "/{suggestion_id}",
    response_model=AiSuggestedExerciseRow,
)
def review_exercise_suggestion(
    suggestion_id: int,
    body: AiSuggestedReviewRequest,
    current_user=Depends(require_admin()),
    db: Session = Depends(get_db),
) -> AiSuggestedExerciseRow:
    row = db.execute(
        text(
            """
            UPDATE ai_suggested_exercises
               SET status = :status,
                   admin_note = :note,
                   promoted_to_exercise_id = :promoted,
                   reviewed_by = :uid,
                   reviewed_at = NOW()
             WHERE id = :id
         RETURNING id, name, condition, doctor_id, clinic_id, plan_job_id,
                   status, promoted_to_exercise_id, created_at, reviewed_at,
                   admin_note
            """
        ),
        {
            "id": suggestion_id,
            "status": body.status,
            "note": body.admin_note,
            "promoted": body.promoted_to_exercise_id,
            "uid": current_user.id,
        },
    ).first()
    db.commit()
    if row is None:
        raise HTTPException(status_code=404, detail="Suggestion not found")
    record_admin_action(
        db,
        actor=current_user,
        action="review",
        resource_type="exercise_suggestion",
        resource_id=suggestion_id,
    )
    return AiSuggestedExerciseRow(
        id=row.id,
        name=row.name,
        condition=row.condition,
        doctor_id=row.doctor_id,
        clinic_id=row.clinic_id,
        plan_job_id=row.plan_job_id,
        status=row.status,
        promoted_to_exercise_id=row.promoted_to_exercise_id,
        created_at=row.created_at.isoformat() if row.created_at else "",
        reviewed_at=row.reviewed_at.isoformat() if row.reviewed_at else None,
        admin_note=row.admin_note,
    )
