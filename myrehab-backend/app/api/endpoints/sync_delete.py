"""
FLT-07: Sync Delete Endpoint

Accepts deletion records from Flutter offline sync manager.
When a user deletes data offline, the sync manager queues the deletion
and sends it here when connectivity is restored.

Security: Uses whitelist-only table mapping + parameterized SQLAlchemy text()
to prevent SQL injection. Owner-scoped deletion (user_id check).
"""

import logging
from typing import List
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session
from sqlalchemy import text

from app.db.database import get_db
from app.schemas.responses import GenericEndpointResponse
from app.api.deps import get_current_user  # P1-6 FIX: was app.core.auth (doesn't exist)
from app.models.user import User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/sync", tags=["sync"])


class SyncDeleteItem(BaseModel):
    """A single deletion record from offline sync."""

    resource_type: str  # "exercise_session", "plan_note", etc.
    resource_id: int
    deleted_at: str  # ISO timestamp

    @field_validator("resource_type")
    @classmethod
    def validate_resource_type(cls, v: str) -> str:
        if v not in ALLOWED_TABLES:
            raise ValueError(f"Unknown resource_type: {v}. Allowed: {list(ALLOWED_TABLES.keys())}")
        return v


class SyncDeleteRequest(BaseModel):
    """Batch delete request from offline sync manager."""

    deletions: List[SyncDeleteItem]


# Table mapping for safe deletion — WHITELIST ONLY
# Keys = Flutter resource_type strings, Values = (table_name, owner_column)
ALLOWED_TABLES: dict[str, tuple[str, str]] = {
    "exercise_session": ("exercise_session_results", "user_id"),
    # REMOVED (P1-7): table does not exist in models
    # "plan_note": ("plan_notes", "user_id"),
    # REMOVED (P1-7): table does not exist in models
    # "patient_feedback": ("patient_feedback", "user_id"),
    "daily_checkin": ("daily_checkins", "user_id"),
}


@router.post("/delete", response_model=GenericEndpointResponse)
def sync_delete(
    request: SyncDeleteRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    FLT-07: Process queued offline deletions.

    Security layers:
    1. Pydantic validator rejects unknown resource_types before handler runs
    2. ALLOWED_TABLES whitelist prevents table injection
    3. SQLAlchemy text() with bound params prevents SQL injection
    4. Owner-scoped: only deletes rows where owner_column = current_user.id
    5. Batch limit: max 50 deletions per request
    """
    if len(request.deletions) > 50:
        raise HTTPException(status_code=400, detail="Max 50 deletions per batch")

    deleted = 0
    errors = []

    for item in request.deletions:
        table_name, owner_col = ALLOWED_TABLES[item.resource_type]

        try:
            # Q3-FIX: defense-in-depth assertion — even though table_name/owner_col
            # come from ALLOWED_TABLES whitelist, verify they are safe identifiers.
            # Prevents SQL injection if whitelist is ever corrupted or expanded carelessly.
            import re as _re

            if not _re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", table_name):
                raise ValueError(f"Unsafe table_name: {table_name}")
            if not _re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", owner_col):
                raise ValueError(f"Unsafe owner_col: {owner_col}")
            # Parameterized query — table/column from whitelist, values bound
            result = db.execute(
                text(f"DELETE FROM {table_name} WHERE id = :rid AND {owner_col} = :uid"),
                {"rid": item.resource_id, "uid": current_user.id},
            )
            if result.rowcount > 0:
                deleted += 1
                logger.info(
                    f"[Sync] Deleted {item.resource_type}#{item.resource_id} "
                    f"for user={current_user.id}"
                )
            else:
                logger.debug(
                    f"[Sync] No rows deleted for {item.resource_type}#{item.resource_id} "
                    f"(not found or not owned by user={current_user.id})"
                )
        except Exception as e:
            logger.warning(f"[Sync] Delete failed: {item.resource_type}#{item.resource_id}: {e}")
            errors.append(f"{item.resource_type}#{item.resource_id}: {type(e).__name__}")

    db.commit()

    return {
        "success": True,
        "deleted": deleted,
        "total_requested": len(request.deletions),
        "errors": errors[:5] if errors else [],
    }
