"""The one authority for "the patient's current plan" (R2, 2026-10-06).

Root it replaces: patient-facing selectors chose a plan by status alone ("an approved
plan with status 'active'"). A delivered revision supersedes the previous version by
clearing its `is_current_version`, and until R2 the replaced row kept its status, so
task generation re-created the work delivery had just deleted, Today served it and the
start/complete guard executed it. Each selector carried its own predicate, and some
had the current-version half and some did not.

Every patient-facing selector reads through `current_plans` (or its clause, for joins
and cross-patient batches; or `is_current_executable`, for a row already loaded):

- current version: `is_current_version IS TRUE` (a FALSE or NULL row is a replaced
  version; the partial unique index allows one current row per patient and clinic);
- approved: `is_approved IS TRUE` (every patient-visible status is reached only
  through the doctor's approval). On by default; `require_approval=False` keeps the
  behaviour of a selector that never applied it (R2 changed only the current-version
  half of those, and no defect was proven in their approval half);
- in the statuses the caller asks for: the executable ones (`lifecycle.EXECUTABLE_STATUSES`,
  delivered and active) by default. A caller may name others (Today renders a paused
  plan; sessions start only on an active one); it never drops the first two halves.

Delivery also sets the replaced plan to `expired` in the same transaction
(plan_writer `_mark_delivered_sync`), so status-only readers (counts, analytics) agree;
rows replaced before that keep their old status, which is why the current-version
predicate stays the deciding one here.

The guard: tests/integration/test_every_plan_status_selector_is_classified.py fails
when a status-based RehabPlan selector outside this module is neither routed through
it nor classified with a reason.
"""

from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy import and_
from sqlalchemy.orm import Session

from app.domain.plan.lifecycle import EXECUTABLE_STATUSES
from app.models.rehab_plan import RehabPlan

# The statuses in which the patient performs a plan (lifecycle.EXECUTABLE_STATUSES).
EXECUTABLE_PLAN_STATUSES: tuple[str, ...] = tuple(sorted(s.value for s in EXECUTABLE_STATUSES))


def _values(statuses: Iterable) -> tuple[str, ...]:
    values = tuple(getattr(s, "value", s) for s in statuses)
    if not values:
        raise ValueError("the current plan is asked for in at least one status")
    return values


def current_plan_clause(statuses: Iterable = EXECUTABLE_PLAN_STATUSES, *, require_approval: bool = True):
    """The predicate of `current_plans` without the patient, for joins and batches."""
    parts = [RehabPlan.is_current_version.is_(True), RehabPlan.status.in_(_values(statuses))]
    if require_approval:
        parts.append(RehabPlan.is_approved.is_(True))
    return and_(*parts)


def current_plans(
    db: Session,
    *,
    patient_id,
    clinic_id: Optional[int] = None,
    statuses: Iterable = EXECUTABLE_PLAN_STATUSES,
    require_approval: bool = True,
):
    """The patient's current plan in `statuses` (executable by default), as a query.

    A query, so a caller can add `.filter(RehabPlan.id == plan_id)`. Newest first.
    `clinic_id` is applied when given.
    """
    query = db.query(RehabPlan).filter(
        RehabPlan.patient_id == patient_id,
        current_plan_clause(statuses, require_approval=require_approval),
    )
    if clinic_id is not None:
        query = query.filter(RehabPlan.clinic_id == clinic_id)
    return query.order_by(RehabPlan.created_at.desc(), RehabPlan.id.desc())


def current_executable_plan(db: Session, *, patient_id: int, clinic_id: Optional[int] = None):
    """The plan the patient performs now, or None."""
    return current_plans(db, patient_id=patient_id, clinic_id=clinic_id).first()


def is_current_executable(plan, *, require_approval: bool = True) -> bool:
    """`current_plans`' default predicate over a row already loaded (start/complete)."""
    if plan is None:
        return False
    status = getattr(plan.status, "value", plan.status)
    return (
        plan.is_current_version is True
        and (plan.is_approved is True or not require_approval)
        and status in EXECUTABLE_PLAN_STATUSES
    )


__all__ = [
    "EXECUTABLE_PLAN_STATUSES",
    "current_executable_plan",
    "current_plan_clause",
    "current_plans",
    "is_current_executable",
]
