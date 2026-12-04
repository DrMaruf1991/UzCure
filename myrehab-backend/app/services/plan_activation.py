"""A delivered plan becomes active on the start date the patient chose.

Owner decision, 2026-10-01: the readiness review is removed. The doctor's
approval is the clinical decision (with the acute activation review recorded
at approval when the first call flagged a current acute concern), and no second
doctor step stands between a delivered plan and the patient. The patient still
acknowledges the plan and chooses a start date inside the doctor's window, and
may delay or pause it.

A delivered plan becomes ACTIVE:

* immediately, when the patient chooses today or an earlier date
  (``POST /plans/{id}/set-start-date``);
* when the chosen date arrives, through the scheduler's periodic
  ``plan_start_activation`` job (``background_scheduler``), which activates
  every due plan, idempotently;
* or when a doctor activates it (``POST /plan-approval/activate/{id}``, kept
  for the mobile doctor app) once the chosen date has come.

All three go through ``activate_delivered_plan``, so each writes the same
``plan_activation`` audit entry and builds the same executable task schedule.
Dates are clinic-local calendar dates (``app/core/clinic_time``).
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.clinic_time import clinic_date_of, clinic_today
from app.domain.plan.lifecycle import TERMINAL_STATUSES, PlanStatus
from app.models.ai_audit_log import AIAuditLog
from app.models.plan_delivery_confirmation import PlanDeliveryConfirmation
from app.models.rehab_plan import RehabPlan

logger = logging.getLogger(__name__)


class PlanActivationRefused(Exception):
    """This plan cannot be activated now; ``status_code`` and ``detail`` say why."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def start_date_reached(plan: RehabPlan, today: date | None = None) -> bool:
    """True when the plan has a start date and that clinic day has come."""
    start = getattr(plan, "planned_start_date", None)
    if start is None:
        return False
    return clinic_date_of(start) <= (today or clinic_today())


def activate_delivered_plan(
    db: Session,
    plan: RehabPlan,
    *,
    actor_user_id: int | None,
    actor_role: str | None,
    today: date | None = None,
) -> dict[str, Any]:
    """Activate one delivered plan whose start date has come, and commit.

    Raises ``PlanActivationRefused`` (nothing written) when the plan is not an
    approved, delivered plan with a start date that has come, and after a
    rollback when the executable task schedule cannot be built.
    """
    if not getattr(plan, "is_approved", False):
        raise PlanActivationRefused(400, "Only an approved plan can be activated.")
    if plan.status in {s.value for s in TERMINAL_STATUSES}:
        raise PlanActivationRefused(409, f"Cannot activate plan in state '{plan.status}'.")
    if plan.status != PlanStatus.DELIVERED.value:
        raise PlanActivationRefused(409, "Plan activation requires prior delivery to the patient.")
    if not plan.planned_start_date:
        raise PlanActivationRefused(409, "Plan activation requires a patient-selected start date.")
    if not start_date_reached(plan, today):
        raise PlanActivationRefused(409, "Plan cannot be activated before the selected start date.")
    if not plan.transition_to(PlanStatus.ACTIVE.value):
        # Never bypass the state machine (CRIT-10): `transition_to` is what sets
        # actual_start_date and activated_at.
        logger.error(
            "[PlanActivation] state machine denied plan %s from '%s' to active", plan.id, plan.status
        )
        raise PlanActivationRefused(
            409, f"Cannot activate plan: invalid transition from '{plan.status}' to 'active'."
        )
    plan.activated_at = plan.activated_at or datetime.now(timezone.utc)

    db.add(
        AIAuditLog(
            audit_id=str(uuid.uuid4()),
            patient_id=plan.patient_id,
            doctor_id=actor_user_id if actor_role == "doctor" else None,
            user_id=actor_user_id,
            action_type="plan_activation",
            input_summary=(
                f"Plan {plan.id} (v{plan.version_number}) activated"
                + ("" if actor_user_id is not None else " on its chosen start date")
            ),
            status="completed",
        )
    )

    # The executable schedule, exactly as activation always built it: the
    # superseded version's future PENDING tasks are retired first (a patient
    # must never perform the union of two prescriptions), then the first
    # window of this plan's tasks is generated in the same transaction.
    try:
        from app.services.task_scheduler import TaskSchedulerService

        scheduler = TaskSchedulerService(db)
        scheduler.retire_superseded_pending_tasks(patient_id=plan.patient_id, keep_plan_id=plan.id)
        scheduled = scheduler.generate_on_approval(plan.id, commit=False)
        if scheduled.get("error"):
            raise RuntimeError(scheduled["error"])
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error(
            "plan_activation_task_generation_failed",
            extra={"plan_id": plan.id, "error": str(exc)[:200]},
        )
        raise PlanActivationRefused(
            503, "Plan activation could not create the executable task schedule."
        ) from exc

    return {
        "plan_id": plan.id,
        "activated_at": plan.activated_at.isoformat(),
        "task_scheduler": scheduled,
    }


def activate_due_plans(db: Session, today: date | None = None) -> dict[str, Any]:
    """Activate every delivered plan whose patient-chosen start date has come.

    Idempotent: an activated plan is no longer ``delivered`` and is not found
    again. A plan qualifies only when it is the patient's current, approved
    version, the patient acknowledged it, and the patient chose its start date
    (``original_start_date`` is written only by that choice), so the date the
    approval pre-filled is never taken as the patient's choice.
    """
    today = today or clinic_today()
    # The date itself is compared in Python, as a clinic-local calendar date
    # (`start_date_reached`): a stored timestamp's zone handling differs by
    # driver, and the candidate set (delivered, acknowledged, date chosen) is
    # small.
    candidates = (
        db.query(RehabPlan)
        .join(
            PlanDeliveryConfirmation,
            (PlanDeliveryConfirmation.plan_id == RehabPlan.id)
            & (PlanDeliveryConfirmation.patient_id == RehabPlan.patient_id),
        )
        .filter(
            RehabPlan.status == PlanStatus.DELIVERED.value,
            RehabPlan.is_approved.is_(True),
            RehabPlan.is_current_version.is_(True),
            RehabPlan.original_start_date.isnot(None),
            RehabPlan.planned_start_date.isnot(None),
            PlanDeliveryConfirmation.acknowledged_at.isnot(None),
        )
        .order_by(RehabPlan.id)
        .all()
    )
    summary: dict[str, Any] = {"date": today.isoformat(), "activated": [], "errors": []}
    seen: set[int] = set()
    for plan in candidates:
        # One plan, one attempt, even if it carries two confirmation rows.
        if plan.id in seen or not start_date_reached(plan, today):
            continue
        seen.add(plan.id)
        try:
            activate_delivered_plan(db, plan, actor_user_id=None, actor_role=None, today=today)
            summary["activated"].append(plan.id)
        except PlanActivationRefused as exc:
            db.rollback()
            summary["errors"].append({"plan_id": plan.id, "error": exc.detail})
        except Exception as exc:  # noqa: BLE001 - one plan must not stop the others
            db.rollback()
            logger.exception("plan_start_activation failed for plan %s", plan.id)
            summary["errors"].append({"plan_id": plan.id, "error": type(exc).__name__})
    return summary
