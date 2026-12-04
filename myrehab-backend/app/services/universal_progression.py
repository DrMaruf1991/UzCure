"""Condition-agnostic execution of clinician-approved progression criteria."""

from typing import Any

_OPERATORS = {
    "lt": lambda actual, target: actual < target,
    "lte": lambda actual, target: actual <= target,
    "eq": lambda actual, target: actual == target,
    "gte": lambda actual, target: actual >= target,
    "gt": lambda actual, target: actual > target,
}


def _valid(criterion: Any, action: str | None = None) -> bool:
    return isinstance(criterion, dict) and bool(
        str(criterion.get("criterion_id", "")).strip()
        and str(criterion.get("metric", "")).strip()
        and str(criterion.get("unit", "")).strip()
        and criterion.get("operator") in _OPERATORS
        and isinstance(criterion.get("threshold"), (int, float))
        and criterion.get("action") in {"advance", "regress", "hold", "escalate"}
        and (action is None or criterion.get("action") == action)
        and criterion.get("basis") == "measurable_outcome"
        and str(criterion.get("evidence_id", "")).strip()
        and str(criterion.get("evidence_version", "")).strip()
    )


def _evaluate(criteria: list[Any], metrics: dict[str, Any]):
    details, missing = [], []
    complete = bool(criteria)
    for criterion in criteria:
        if not _valid(criterion):
            complete = False
            continue
        metric, reading = criterion["metric"], metrics.get(criterion["metric"])
        if not isinstance(reading, (int, float)):
            missing.append(metric)
            complete, met = False, False
        else:
            met = bool(_OPERATORS[criterion["operator"]](reading, criterion["threshold"]))
        details.append(
            {
                "criterion": criterion["criterion_id"],
                "metric": metric,
                "unit": criterion["unit"],
                "is_met": met,
                "current_value": reading,
                "threshold": criterion["threshold"],
                "evidence_id": criterion["evidence_id"],
                "evidence_version": criterion["evidence_version"],
                "action": criterion["action"],
            }
        )
    return details, missing, complete


def evaluate_phase_readiness(
    current_phase: int,
    progress_criteria: list[Any],
    regress_criteria: list[Any],
    patient_metrics: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate complete policies; free text or missing evidence fails closed."""
    advance, missing_a, advance_complete = _evaluate(progress_criteria, patient_metrics)
    regress, missing_r, regress_complete = _evaluate(regress_criteria, patient_metrics)
    met_actions = {item["action"] for item in advance + regress if item["is_met"]}
    if "escalate" in met_actions:
        action = "escalate"
    elif "regress" in met_actions:
        action = "regress"
    elif "hold" in met_actions:
        action = "hold"
    elif advance_complete and bool(advance) and all(item["is_met"] for item in advance):
        action = "advance"
    else:
        action = "hold"
    details = advance + regress
    missing = sorted(set(missing_a + missing_r))
    return {
        "current_phase": current_phase,
        "recommended_action": action,
        "ready_to_advance": action == "advance",
        "needs_regression": action == "regress",
        "confidence": 1.0 if action != "hold" and not missing else 0.0,
        "met_count": sum(bool(item["is_met"]) for item in details),
        "total_count": len(details),
        "summary": "Structured criteria evaluated."
        if details
        else "Clinician review is required; no approved evaluation policy is configured.",
        "warnings": (
            ["clinician_review_required"] if not (advance_complete or regress_complete) else []
        )
        + (["measurements_missing"] if missing else []),
        "criteria_details": details,
        "missing_measurements": missing,
    }


def get_missing_measurements(
    progress_criteria: list[Any], patient_metrics: dict[str, Any]
) -> list[str]:
    """Do not infer measurement names from free-text clinical criteria."""
    return sorted(
        {
            criterion["metric"]
            for criterion in progress_criteria
            if _valid(criterion) and criterion["metric"] not in patient_metrics
        }
    )
