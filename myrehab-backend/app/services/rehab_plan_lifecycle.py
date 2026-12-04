"""Rehab plan lifecycle helpers — current-version invariant enforcement.

Invariant: at most one row per (patient_id, clinic_id) carries
`is_current_version=true`. Any code path that inserts a new "current" plan
MUST call `demote_other_current_plans(...)` first (or use
`promote_as_current_plan(...)` which wraps both steps).

A partial unique index in migration `vNNN_rehab_plans_one_current_per_patient_clinic`
enforces this at the DB layer; these helpers prevent the application from
hitting that constraint during normal flows.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.rehab_plan import RehabPlan


def demote_other_current_plans(
    db: Session,
    *,
    patient_id: int,
    clinic_id: int,
    exclude_plan_id: int | None = None,
) -> int:
    """Set `is_current_version=False` on all current plans for the partition.

    Caller is responsible for `db.flush()` / `db.commit()`.

    Args:
        db: active SQLAlchemy session.
        patient_id: target partition.
        clinic_id: target partition.
        exclude_plan_id: if given, that plan is left as `is_current_version=True`.

    Returns:
        Number of rows demoted.
    """
    query = db.query(RehabPlan).filter(
        RehabPlan.patient_id == patient_id,
        RehabPlan.clinic_id == clinic_id,
        RehabPlan.is_current_version.is_(True),
    )
    if exclude_plan_id is not None:
        query = query.filter(RehabPlan.id != exclude_plan_id)

    return query.update(
        {RehabPlan.is_current_version: False},
        synchronize_session=False,
    )


def promote_as_current_plan(db: Session, plan: RehabPlan) -> None:
    """Mark `plan` as the current plan for its partition and demote the rest.

    Must be called BEFORE `db.add(plan)` is committed (the plan's id is
    inspected only if it is already persisted).
    """
    demote_other_current_plans(
        db,
        patient_id=plan.patient_id,
        clinic_id=plan.clinic_id,
        exclude_plan_id=plan.id,
    )
    plan.is_current_version = True
