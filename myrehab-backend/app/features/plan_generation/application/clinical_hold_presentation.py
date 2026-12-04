"""Presentation of known internal hold framing; never clinical decision logic.

Only exact server framing and known provenance terms are translated. Unknown
clinical prose, including negation, is preserved. Stored findings are immutable.
"""

from __future__ import annotations

import re
from typing import Any, Mapping


_MISSING_PREFIX = re.compile(
    r"^\d+ required fact\(s\) missing: reconcile, do not spend(?: — missing: )?"
)
_REPLACEMENTS = {
    "supplied policy contains no": "available assessment criteria contain no",
    "No acute-danger taxonomy rules were supplied": "No criteria for immediate clinical danger were available",
    "acute-danger taxonomy rules": "criteria for immediate clinical danger",
    "acute-danger taxonomy rule": "criterion for immediate clinical danger",
    "acute-danger taxonomy": "criteria for immediate clinical danger",
    "(case_history)": "(case history)",
    "(patient360:profile)": "(patient profile)",
}


def clinician_text(value: str) -> str:
    """No sentence removal, summarization, or inferred clinical instruction."""
    text = value
    for prefix in (
        "The assessment proposed HOLD:",
        "The assessment proposed BLOCK:",
        "HOLD:",
        "BLOCK:",
    ):
        if text.startswith(prefix):
            text = "Clinical review required:" + text[len(prefix) :]
            break
    text = _MISSING_PREFIX.sub("", text)
    if not text and value:
        text = "Required clinical information is missing."
    text = re.sub(
        r"^\d+ acute finding\(s\) unresolved: resolve with the clinician, do not spend",
        "Current acute findings require clinician clarification",
        text,
    )
    for internal, clinical in _REPLACEMENTS.items():
        text = text.replace(internal, clinical)
    return text


def clinician_finding(finding: Mapping[str, Any]) -> dict[str, Any]:
    row = dict(finding)
    requests = row.get("clinician_requests")
    if isinstance(requests, list) and requests and all(isinstance(x, str) for x in requests):
        row["detail"] = "; ".join(clinician_text(x) for x in requests)
    elif isinstance(row.get("detail"), str):
        row["detail"] = clinician_text(row["detail"])
    return row


def public_clinical_assessment(
    assessment: Mapping[str, Any], *, project_findings: bool = True
) -> dict[str, Any]:
    result = dict(assessment)
    if result.get("artifact_type") != "clinical_context_assessment":
        return result
    if result.get("presentation_format") == "typed_assessment/1":
        # Dynamic assessment prose is already authored for the selected
        # language; UI state labels are typed. Legacy English framing rules
        # must not rewrite it or invent another English sentence.
        return result
    for key in ("required_clinician_inputs", "clinical_data_conflicts", "uncertainty"):
        if isinstance(result.get(key), list):
            result[key] = [clinician_text(x) if isinstance(x, str) else x for x in result[key]]
    hold = result.get("hold")
    if isinstance(hold, Mapping) and isinstance(hold.get("reasons"), list):
        result["hold"] = {
            **hold,
            "reasons": [
                clinician_finding(row) if isinstance(row, Mapping) else row
                for row in hold["reasons"]
            ],
        }
    if project_findings and isinstance(result.get("findings"), list):
        result["findings"] = [
            clinician_finding(x) if isinstance(x, Mapping) else x for x in result["findings"]
        ]
    return result
