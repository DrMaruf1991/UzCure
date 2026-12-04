"""Fail-closed discharge-planning boundary.

The former implementation generated condition-based readiness criteria, equipment,
follow-up schedules, home modifications, and escalation instructions from
application-authored clinical tables. Those tables were removed. Discharge content
must come from the patient's approved longitudinal plan and retrieved evidence.
"""

from typing import Any


READINESS_CRITERIA: dict[str, dict[str, Any]] = {}
_READINESS_ALIASES: dict[str, str] = {}
DME_BY_CONDITION: dict[str, list[dict[str, Any]]] = {}
_DME_ALIASES: dict[str, str] = {}


class DischargePlanningService:
    """Withhold discharge recommendations until approved inputs are connected."""

    @staticmethod
    def _withheld(component: str) -> dict[str, Any]:
        return {
            "status": "clinician_input_required",
            "component": component,
            "generated": False,
            "reason": "No approved patient-specific discharge criteria and evidence were supplied.",
        }

    def generate_discharge_plan(self, **_: Any) -> dict[str, Any]:
        return self._withheld("discharge_plan")

    def _default_readiness(self) -> list[dict[str, Any]]:
        return []
