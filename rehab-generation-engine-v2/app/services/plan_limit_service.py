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
    """Return the number of plan slots the patient occupies.

    A slot is a plan the patient is using or is about to use:
      * the CURRENT version (is_current_version) in an active status, at most
        one per clinic (uq_rehab_plans_one_current_per_patient_clinic);
      * an `approved` plan not yet delivered that is NEWER than the clinic's
        current version, i.e. waiting to replace it.

    A delivery supersedes the previous version by clearing its
    is_current_version (and, since R2, setting an in-force status to `expired`;
    rows superseded earlier keep `delivered`/`active`). Counting by status alone made
    every superseded version hold a slot forever: after two deliveries every
    new Generate was refused 409 PLAN_LIMIT_EXCEEDED (register C7-5). An
    approved plan older than the version the patient now uses was overtaken by
    a later delivery and waits for nothing.
    """
    if patient_id is None:
        return 0
    current = (
        db.query(RehabPlan.id, RehabPlan.clinic_id)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.is_current_version.is_(True),
            RehabPlan.status.in_(ACTIVE_PLAN_STATUSES),
        )
        .all()
    )
    newest_current = {}
    for plan_id, clinic_id in current:
        newest_current[clinic_id] = max(int(plan_id), newest_current.get(clinic_id, 0))
    waiting = (
        db.query(RehabPlan.id, RehabPlan.clinic_id)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.is_current_version.is_not(True),
            RehabPlan.status == "approved",
        )
        .all()
    )
    pending = sum(
        1 for plan_id, clinic_id in waiting if int(plan_id) > newest_current.get(clinic_id, 0)
    )
    return len(current) + pending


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
