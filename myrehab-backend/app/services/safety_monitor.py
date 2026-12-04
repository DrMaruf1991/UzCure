"""
Patient Safety Monitoring Service
=================================
Runtime safety evaluation during rehabilitation.

MANDATE: UzCure hardcodes NO clinical knowledge outside the exercise registry.
There is no static red-flag list, no fixed pain/fatigue cut-off, and no
hardcoded stop-criteria dictionary here. The only threshold this service acts on
is the PATIENT-SPECIFIC one the plan itself carries — `stop_if_pain_exceeds`,
which the LLM/clinician set per exercise for THIS patient. Runtime monitoring
compares the patient's reported pain against their own plan threshold and routes
a deterioration signal to the doctor. Symptom-level red flags are the plan's
`safety_alerts` (LLM+evidence derived) — not re-derived from a hardcoded table
here.
"""

import logging
from typing import Optional, Dict, Any

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


from app.domain.plan.lifecycle import EXECUTABLE_STATUSES as _EXEC_STATUSES

# The same definition the execution gate uses. A threshold that is only found
# for `active` is a threshold that is not enforced for the status patients
# actually run on.
_EXECUTABLE_STATUS_VALUES = sorted(s.value for s in _EXEC_STATUSES)


def patient_plan_pain_threshold(db: Session, patient_id: int) -> Optional[int]:
    """The patient's own pain stop-threshold, derived from their plan.

    Returns the tightest (minimum) ``stop_if_pain_exceeds`` across the exercises
    of the patient's current plan — the most conservative patient-specific bar
    the clinician/LLM set. Returns None when the patient has no live plan (no
    plan to violate → no plan-driven monitoring fires). NO hardcoded default:
    the threshold is always the plan's, never a house number.
    """
    from sqlalchemy import func

    from app.models.plan_exercise import PlanExercise
    from app.models.rehab_plan import RehabPlan

    row = (
        db.query(func.min(PlanExercise.stop_if_pain_exceeds))
        .join(RehabPlan, PlanExercise.plan_id == RehabPlan.id)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.is_approved.is_(True),
            # EXECUTABLE, not just ACTIVE.
            #
            # `EXECUTABLE_STATUSES` was introduced so a DELIVERED plan -- the
            # status the v2 pipeline actually ends at -- can be performed. This
            # filter was left behind on `== "active"`, and the consequence is
            # the worst possible pairing: the patient may now execute a
            # delivered plan while `patient_plan_pain_threshold` returns None
            # for it, so `get_execution_hold` never holds and the
            # doctor-approved pain stop-rule is not enforced server-side.
            #
            # Before executability changed, a delivered plan returned 409 on
            # every Start/Done, so the gap was inert. Making the plan runnable
            # ARMED it. Proven by probe:
            #   status=delivered  is_executable=True   threshold=None
            #   status=active     is_executable=True   threshold=4
            RehabPlan.status.in_(_EXECUTABLE_STATUS_VALUES),
            RehabPlan.is_current_version.is_(True),
            PlanExercise.stop_if_pain_exceeds.isnot(None),
        )
        .scalar()
    )
    return int(row) if row is not None else None


class SafetyMonitor:
    """Monitors patient safety during rehabilitation against the patient's own
    plan-derived thresholds. Holds no hardcoded clinical thresholds or lists."""

    def __init__(self, db: Session):
        self.db = db

    def check_exercise_safety(
        self,
        patient_id: int,
        pain_level: int,
        fatigue_level: int,
        exercise_type: str,
        baseline_thresholds: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """Check reported pain against the patient's plan-derived stop-threshold.

        `fatigue_level`/`exercise_type` are accepted for call-site compatibility;
        no hardcoded fatigue cut-off is applied (the plan carries no fatigue
        threshold to derive one from). An explicit `baseline_thresholds`
        ``max_pain_tolerance`` (e.g. a clinician override) wins over the plan
        minimum.

        `assessment_status` states what was judged: NOT_REPORTED (no pain score,
        nothing to judge), UNASSESSED (a score, but no patient-specific
        threshold recorded: `safe_to_continue` is None and the report goes to
        clinician review -- an unjudged score is never "safe"), or ASSESSED.
        """
        if pain_level is None:
            return {
                "safe_to_continue": None,
                "assessment_status": "NOT_REPORTED",
                "code": None,
                "warnings": [],
                "actions": [],
                "escalate": False,
            }

        threshold = (baseline_thresholds or {}).get("max_pain_tolerance")
        if threshold is None:
            threshold = patient_plan_pain_threshold(self.db, patient_id)
        if threshold is None:
            return {
                "safe_to_continue": None,
                "assessment_status": "UNASSESSED",
                "code": "PLAN_STOP_THRESHOLD_UNAVAILABLE",
                "warnings": [],
                "actions": ["clinician_review"],
                "escalate": True,
            }

        result = {
            "safe_to_continue": True,
            "assessment_status": "ASSESSED",
            "code": None,
            "warnings": [],
            "actions": [],
            "escalate": False,
        }
        if pain_level > threshold:
            result["safe_to_continue"] = False
            result["code"] = "PAIN_ABOVE_PLAN_STOP_THRESHOLD"
            result["warnings"].append(
                f"Pain {pain_level}/10 exceeds this patient's plan threshold ({threshold}/10)"
            )
            result["actions"].append("stop_exercise")
            result["actions"].append("notify_doctor")
            result["escalate"] = True

        return result

    def analyze_pain_trend(self, patient_id: int, days: int | None = None) -> Dict[str, Any]:
        """Fail closed until the patient plan prescribes a trend window and rule."""
        return {
            "trend": "clinician_config_required",
            "recommendation": None,
            "escalate": False,
        }

    def _create_safety_alert(
        self, patient_id: int, alert_type: str, message: str, severity: str = "high"
    ) -> None:
        """Create an alert for the patient's doctor via the notification router."""
        try:
            from app.services.notification_router import notify as _sm_notify

            _sm_pname = f"#{patient_id}"
            try:
                from app.models.patient import Patient as _SMP
                from app.models.user import User as _SMU

                _smp = self.db.query(_SMP).filter(_SMP.id == patient_id).first()
                if _smp and _smp.user_id:
                    _smu = self.db.query(_SMU).filter(_SMU.id == _smp.user_id).first()
                    if _smu and getattr(_smu, "full_name", None):
                        _sm_pname = _smu.full_name
            except Exception:
                pass
            _sm_notify(
                self.db,
                "patient_alert",
                patient_id=patient_id,
                template_key="patient_alert",
                template_params={
                    "patient_id": patient_id,
                    "patient_name": _sm_pname,
                    "kind": "deterioration",
                    "detail": message,
                },
                severity=severity,
            )
            logger.warning(f"Safety notification created: {alert_type} for patient {patient_id}")
        except Exception as e:
            logger.error(f"Failed to create safety notification: {e}")
            self.db.rollback()


def get_safety_monitor(db: Session) -> SafetyMonitor:
    """Dependency for safety monitoring."""
    return SafetyMonitor(db)
