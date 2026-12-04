"""
Plan Limit Service
==================
Enforces a hard limit on the number of rehabilitation plans a single patient
can have simultaneously.

Business rule:
    A patient may have at most MAX_PLANS_PER_PATIENT *active* rehab plans.
    Plans in terminal/dead statuses (rejected, blocked, expired) are excluded
    from the count so doctors are not locked out by abandoned drafts.

The check is enforced:
    1. At the top of the generation endpoints (before the expensive LLM call)
    2. At plan save time (defense-in-depth in case a plan is saved via a path
       that bypasses the generation pipeline)
"""

from __future__ import annotations

import logging
from typing import Final

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.rehab_plan import RehabPlan
from app.core.config import settings

logger = logging.getLogger(__name__)

# Statuses that count toward the patient plan limit. Only plans the patient
# is actually using (or about to use) consume a slot. Drafts the doctor abandoned
# and completed plans must not lock the doctor out of generating a new plan.
ACTIVE_PLAN_STATUSES: Final[frozenset[str]] = frozenset(
    {
        "approved",
        "delivered",
        "active",
        "paused",
    }
)


def count_active_plans_for_patient(db: Session, patient_id: int) -> int:
    """Return the number of non-terminal rehab plans for the given patient."""
    if patient_id is None:
        return 0
    return (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.status.in_(ACTIVE_PLAN_STATUSES),
        )
        .count()
    )


def assert_patient_can_have_new_plan(db: Session, patient_id: int) -> None:
    """Raise HTTPException 400 if the patient already has the maximum
    number of active rehab plans.

    Skips the check when ``patient_id`` is falsy so callers that pass through
    a plan template (no patient attached yet) are unaffected.
    """
    if not patient_id:
        return

    count = count_active_plans_for_patient(db, patient_id)
    max_plans = settings.MAX_PLANS_PER_PATIENT
    if count >= max_plans:
        logger.warning(
            "[PlanLimit] Blocked new plan creation for patient_id=%s (active_plans=%s, max=%s)",
            patient_id,
            count,
            max_plans,
        )
        raise HTTPException(
            status_code=400,
            detail={
                "code": "PATIENT_PLAN_LIMIT_EXCEEDED",
                "message": (
                    f"Patient already has {count} active rehab plans "
                    f"(max: {max_plans}). Expire or delete an "
                    f"existing plan before generating a new one."
                ),
                "max_plans": max_plans,
                "current_count": count,
            },
        )
