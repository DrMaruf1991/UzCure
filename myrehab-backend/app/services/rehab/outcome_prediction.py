"""Fail-closed outcome-prediction boundary.

Application-authored prognostic weights and clinical cutoffs were removed. A future
prediction implementation must load the identified patient's longitudinal record,
use a validated and versioned model, preserve applicability/provenance, and require
clinician review.
"""

from typing import Any


class OutcomePredictionEngine:
    """Withhold predictions until a validated patient-linked model is available."""

    @staticmethod
    def _withheld(component: str) -> dict[str, Any]:
        return {
            "status": "clinician_input_required",
            "component": component,
            "predicted": False,
            "reason": (
                "No validated, versioned prediction model linked to the complete "
                "patient record was supplied."
            ),
        }

    def predict_all(self, **_: Any) -> dict[str, Any]:
        return self._withheld("outcome_prediction")

    def predict_fim_gain(self, data: dict[str, Any]) -> dict[str, Any]:
        del data
        return self._withheld("fim_gain")

    def predict_discharge(self, data: dict[str, Any]) -> dict[str, Any]:
        del data
        return self._withheld("discharge_destination")

    def predict_fall_risk(self, data: dict[str, Any]) -> dict[str, Any]:
        del data
        return self._withheld("fall_risk")

    def predict_readmission(self, data: dict[str, Any]) -> dict[str, Any]:
        del data
        return self._withheld("readmission")

    def predict_condition_specific(self, body_system: str, data: dict[str, Any]) -> dict[str, Any]:
        del body_system, data
        return self._withheld("condition_specific_outcome")

    def predict_return_to_work(self, data: dict[str, Any]) -> dict[str, Any]:
        del data
        return self._withheld("return_to_work")
