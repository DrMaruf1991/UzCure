"""One severity on every alert the doctor reads (owner rule: alerts and acute concerns in red).

The review screen rendered an acute concern red only when its currency was
CURRENT_UNRESOLVED, and an UNCERTAIN acute concern, a drug-interaction alert, a
safety alert and a generation draft awaiting the doctor amber: the engine
exposed no severity, so the screen inferred one from a single field. Every
doctor-facing read now carries `alert_severity` on each alert record:

    "critical"   render red
    "attention"  render amber
    "none"       not an alert

A read projection over server-owned codes and states, never clinical text: no
keyword, no threshold. Acute is the first call's contextual judgement
(safety_review); this only maps that judgement and the records' own types to a
display severity. An edit never stores it (`strip_alert_severity`).
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

CRITICAL = "critical"
ATTENTION = "attention"
NONE = "none"
FIELD = "alert_severity"

# MINIMUM SAFETY LAYER (owner, 2026-10-07, supersedes "every alert red" of
# 2026-10-05): red is kept for a genuine acute concern and a Block interaction.
# The plan's own safety alerts are its content ("none"); a Caution interaction
# and a draft awaiting the doctor are attention, not alarms.
CRITICAL_ESCALATIONS = frozenset({"acute_activation_review"})
_CRITICAL_INTERACTIONS = frozenset({"block"})
_ATTENTION_INTERACTIONS = frozenset({"caution"})
# A FINDING'S SEVERITY FOLLOWS ITS GATE CLASS (domain/review_gate). A safety
# decision - graded HOLD/BLOCK by the engine, or an acute signal the first call
# did not dismiss - is red. A finding the engine graded PROCEED is the plan's
# record, not an alarm ("none"): rendering every PROCEED row amber made the
# bookkeeping of staging hip 092c21f0 look like work (owner rule 2026-10-11,
# minimum safety layer). Any other grade (DOCTOR_ATTENTION, TECHNICAL_FAILURE)
# and a row stored without its grade ask for attention.
_RECORD_OUTCOMES = frozenset({"PROCEED"})


def _interaction_severity(row: dict) -> str:
    severity = str(row.get("severity") or "").lower()
    if severity in _CRITICAL_INTERACTIONS:
        return CRITICAL
    return ATTENTION if severity in _ATTENTION_INTERACTIONS else NONE


def _finding_severity(row: dict) -> str:
    from app.features.plan_generation.domain.review_gate import SAFETY_DECISION, finding_gate

    if finding_gate(row) == SAFETY_DECISION:
        return CRITICAL
    return NONE if str(row.get("outcome") or "").upper() in _RECORD_OUTCOMES else ATTENTION


def _review_severity(review: dict) -> str:
    state = str(review.get("state") or "").upper()
    if state == "ACUTE_ACTIVATION_REVIEW":
        return CRITICAL
    concerns = [row for row in review.get("concerns") or [] if isinstance(row, dict)]
    status = str(review.get("current_acute_status") or "").upper()
    # An acute concern the first call did not dismiss, certain or not, and a
    # current-acute judgement of UNCERTAIN, are red (owner rule).
    if concerns or status in {"UNCERTAIN", "CURRENT_UNRESOLVED"}:
        return CRITICAL
    return ATTENTION if state == "DOCTOR_ATTENTION" else NONE


def annotate_alert_severity(result: dict[str, Any]) -> dict[str, Any]:
    """A copy of a doctor-facing result with `alert_severity` on every alert."""
    if not isinstance(result, dict):
        return result
    out = dict(result)
    if isinstance(result.get("safety_alerts"), list):
        out["safety_alerts"] = [
            {**row, FIELD: NONE} if isinstance(row, dict) else row
            for row in result["safety_alerts"]
        ]
    if isinstance(result.get("drug_interactions"), list):
        out["drug_interactions"] = [
            {
                **row,
                FIELD: _interaction_severity(row),
            }
            if isinstance(row, dict)
            else row
            for row in result["drug_interactions"]
        ]
    if isinstance(result.get("findings"), list):
        out["findings"] = [
            {**row, FIELD: _finding_severity(row)} if isinstance(row, dict) else row
            for row in result["findings"]
        ]
    if isinstance(result.get("escalation_reasons"), list):
        out["escalation_reasons"] = [
            {**row, FIELD: CRITICAL if row.get("code") in CRITICAL_ESCALATIONS else ATTENTION}
            if isinstance(row, dict)
            else row
            for row in result["escalation_reasons"]
        ]
    meta = result.get("__meta")
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    review = artifact.get("safety_review") if isinstance(artifact, dict) else None
    if isinstance(review, dict):
        review = {
            **review,
            FIELD: _review_severity(review),
            "concerns": [
                {**row, FIELD: CRITICAL} if isinstance(row, dict) else row
                for row in review.get("concerns") or []
            ],
        }
        out["__meta"] = {**meta, "artifact": {**artifact, "safety_review": review}}
    return out


def strip_alert_severity(result: dict[str, Any]) -> dict[str, Any]:
    """The same result without the read annotation (an edit never stores it)."""
    out = deepcopy(result)
    for key in ("safety_alerts", "drug_interactions", "escalation_reasons", "findings"):
        for row in out.get(key) or [] if isinstance(out.get(key), list) else []:
            if isinstance(row, dict):
                row.pop(FIELD, None)
    return out
