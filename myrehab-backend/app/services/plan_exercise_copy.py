"""One copy of a plan's exercises into a new version: every column, exactly as stored.

A new version is a revision of the same prescription, not a new one. A copy that
lists columns by hand drops whatever it forgets (phase, clinic, contraindications,
safety level, evidence, media identity) and, with `or <default>`, turns a dose that
was never set into one nobody prescribed. The columns are read from the model, so a
column added later is copied without anyone remembering to add it here.
"""

from __future__ import annotations

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.models.plan_exercise import PlanExercise

# A version's own identity and clock; everything else is the prescription.
_VERSION_OWN = frozenset({"id", "plan_id", "created_at", "updated_at"})


def copied_plan_exercise(row: PlanExercise, *, to_plan_id: int) -> PlanExercise:
    """A new row for `to_plan_id` carrying every stored value of `row`, NULLs included.

    Every column is passed explicitly, so the model's column defaults (which apply
    only to an omitted value) can never stand in for an unset dose.
    """
    values = {
        attr.key: getattr(row, attr.key)
        for attr in inspect(PlanExercise).column_attrs
        if attr.key not in _VERSION_OWN
    }
    return PlanExercise(plan_id=to_plan_id, **values)


def copy_active_plan_exercises(db: Session, *, from_plan_id: int, to_plan_id: int) -> int:
    """Copy the active exercises of one plan version into another; returns the count."""
    rows = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == from_plan_id, PlanExercise.is_active == True)  # noqa: E712
        .order_by(PlanExercise.phase_number, PlanExercise.sort_order, PlanExercise.id)
        .all()
    )
    for row in rows:
        db.add(copied_plan_exercise(row, to_plan_id=to_plan_id))
    return len(rows)
