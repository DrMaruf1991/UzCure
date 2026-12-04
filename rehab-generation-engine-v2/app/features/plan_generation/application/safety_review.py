"""GENERATE BROADLY, WARN PRECISELY.

A clinical concern the first call raises is information for the doctor, not a
reason to return no plan. Until 2026-09-30 any acute finding, contradiction,
missing stability fact or model-proposed HOLD ended the run at layer 1 as
`needs_clinician_input`, so a case history that mentioned an acute event left
the doctor with a question and nothing to review. The owner's rule replaces
that with three states, and this module is the only place they are decided:

- NORMAL: no credible current acute concern.
- DOCTOR_ATTENTION: something uncertain or conflicting that the doctor must see,
  but not a confirmed current emergency.
- ACUTE_ACTIVATION_REVIEW: the first call judged a current, unresolved acute
  condition PRESENT (or proposed BLOCK). The full clinician-facing plan is still
  generated; it carries a top-level warning and cannot be approved for the
  patient until the doctor records that the care state permits activation.

NO CLINICAL VOCABULARY LIVES HERE. Whether "acute" in a sentence is current,
historical, negated, resolved, a family history or a differential is the first
call's contextual reading, returned as each finding's `state`. This module maps
that reading and the policy gate's disposition onto a review state; it never
reads case text, never matches a keyword and never holds a disease list.

Privacy and technical stops are not clinical concerns and never pass through
here: they still stop the run before any plan exists.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

NORMAL = "NORMAL"
DOCTOR_ATTENTION = "DOCTOR_ATTENTION"
ACUTE_ACTIVATION_REVIEW = "ACUTE_ACTIVATION_REVIEW"
STATES = (NORMAL, DOCTOR_ATTENTION, ACUTE_ACTIVATION_REVIEW)

# The one decision a doctor records to release an acute-flagged plan.
ACTIVATION_PERMITTED = "ACTIVATION_PERMITTED"
ACUTE_REVIEW_FLAG = "acute_review_decision"

# Gate findings that are privacy or integrity stops. A run carrying one of
# these is not a clinical question and must keep stopping.
_NON_CLINICAL_STOPS = frozenset(
    {
        "PRIVACY_FIELD_NOT_ALLOWED",
        "PRIVACY_RESIDUAL_IDENTIFIER",
        "UNKNOWN_PRIVACY_CLASSIFICATION",
        "REGISTRY_ID_INVALID",
    }
)


# WHETHER A CONCERN IS CURRENT is the first call's contextual reading, returned
# per acute finding as `currency`. It is a different question from how certain
# the diagnosis is (`state`): live staging jobs on 30 Sep 2026 reported current,
# unevaluated chest pain and new post-operative calf swelling as UNCERTAIN (the
# diagnosis not confirmed), and without this reading they were not held.
CURRENT_UNRESOLVED = "CURRENT_UNRESOLVED"
# Call 1's REQUIRED answer to "is there a current, unresolved acute condition?"
# (llm_functions current_acute_status). It was only implied by whether the model
# filled acute_findings: staging k01 (2026-10-01) judged one emergency HOLD in all
# four languages, and ru (empty list) and uz (written as a missing fact) reached
# only DOCTOR_ATTENTION, so Patient activation was not held.
NOT_CURRENT = frozenset({"RESOLVED_OR_HISTORICAL", "NEGATED"})


def _currency(row: Mapping[str, Any]) -> str:
    return str(row.get("currency") or "").strip().upper()


def _dismissed(row: Mapping[str, Any]) -> bool:
    """A mention the first call read as historical, resolved or negated, or as absent."""
    return (
        str(row.get("state") or "").upper() == "ABSENT" or _currency(row) in NOT_CURRENT
    )


def _current(row: Mapping[str, Any]) -> bool:
    currency = _currency(row)
    if currency:
        return currency == CURRENT_UNRESOLVED
    # An assessment written before `currency` existed: PRESENT was the only
    # statement of a current condition it could make.
    return str(row.get("state") or "").upper() == "PRESENT"


def is_active_acute_finding(row: Mapping[str, Any]) -> bool:
    """A finding the first call did not dismiss: neither ABSENT nor read as
    negated, historical or resolved. The one reading of "unresolved" shared by
    the review state and the budget's acute count (C3-6)."""
    return isinstance(row, Mapping) and not _dismissed(row)


def is_clinical_hold(disposition: str, findings: Iterable[Mapping[str, Any]]) -> bool:
    """True when a HOLD/BLOCK came only from clinical findings.

    Only such a stop is converted into a generated plan with a review state.
    Any privacy or registry-integrity finding keeps the stop.
    """
    if str(disposition or "").upper() not in {"HOLD", "BLOCK"}:
        return False
    for finding in findings or ():
        kind = str(finding.get("rule_kind") or finding.get("kind") or "").upper()
        if kind in _NON_CLINICAL_STOPS:
            return False
    return True


def _text(value: Any, limit: int = 600) -> str:
    return str(value or "").strip()[:limit]


def classify(
    *,
    acute_findings: Sequence[Mapping[str, Any]],
    proposed_disposition: str,
    gate_disposition: str,
    blocking_missing_facts: Sequence[str] = (),
    contradictions: Sequence[Mapping[str, Any]] = (),
    current_acute_status: str = "",
) -> str:
    """The review state from the first call's own contextual judgement.

    current_acute_status is the model's required judgement and decides first; an
    assessment saved before it existed is read from its findings as before.
    """
    active = [
        row for row in acute_findings or () if isinstance(row, Mapping) and not _dismissed(row)
    ]
    proposed = str(proposed_disposition or "").upper()
    status = str(current_acute_status or "").upper()
    # Generic disposition is not a temporal finding. With the current schema,
    # NONE/UNCERTAIN cannot become a current emergency merely because another
    # clinical concern caused BLOCK. Preserve legacy assessments that predate
    # the explicit current-status contract.
    if (status == CURRENT_UNRESOLVED or any(_current(row) for row in active)
        or (not status and proposed == "BLOCK")):
        return ACUTE_ACTIVATION_REVIEW
    if (
        active
        or status == "UNCERTAIN"
        or proposed in {"HOLD", "BLOCK"}
        or str(gate_disposition or "").upper() in {"HOLD", "BLOCK"}
        or list(blocking_missing_facts or ())
        or list(contradictions or ())
    ):
        return DOCTOR_ATTENTION
    return NORMAL


def build_safety_review(
    *,
    assessment: Mapping[str, Any],
    gate_disposition: str,
    hold_details: Sequence[Any] = (),
    blocking_missing_facts: Sequence[str] = (),
    target_language: str = "",
    source_bound_localization: bool = False,
) -> dict[str, Any]:
    """The signed record the plan carries: state, why, and what to verify.

    `hold_details` are the first call's quote-verified explanations
    (clinical_hold.project_clinical_hold_details); their text is kept as the
    model wrote it in the plan's language, their quotations verbatim.
    """
    quality = assessment.get("data_quality") or {}
    contradictions = [
        row for row in quality.get("contradictions") or [] if isinstance(row, Mapping)
    ]
    acute = [row for row in assessment.get("acute_findings") or [] if isinstance(row, Mapping)]
    proposed = str(assessment.get("proposed_disposition") or "").upper()
    status = str(assessment.get("current_acute_status") or "").upper()
    state = classify(
        acute_findings=acute,
        proposed_disposition=proposed,
        gate_disposition=gate_disposition,
        blocking_missing_facts=blocking_missing_facts,
        contradictions=contradictions,
        current_acute_status=status,
    )
    details = {}
    for item in hold_details or ():
        row = item.as_dict() if hasattr(item, "as_dict") else dict(item)
        details[str(row.get("rule_id") or "")] = row
    concerns: list[dict[str, Any]] = []
    for row in acute:
        signal = str(row.get("state") or "UNCERTAIN").upper()
        if _dismissed(row):
            continue
        rule_id = _text(row.get("rule_id"), 120)
        detail = details.get(rule_id) or {}
        concerns.append(
            {
                "rule_id": rule_id,
                "state": signal,
                "currency": _currency(row) or ("CURRENT_UNRESOLVED" if _current(row) else "UNCLEAR"),
                "source_ids": [str(v) for v in row.get("source_ids") or []][:8],
                "concern": _text(detail.get("patient_specific_concern")),
                "concern_citation": _text(detail.get("concern_citation"), 20),
                "supporting_evidence": [
                    {
                        "source_id": _text(ev.get("source_id"), 120),
                        "source_quote": _text(ev.get("source_quote"), 1000),
                    }
                    for ev in detail.get("supporting_evidence") or []
                    if isinstance(ev, Mapping)
                ][:4],
                "urgency": _text(detail.get("urgency")),
                "required_action": _text(detail.get("required_action")),
                "reassessment_criteria": [
                    _text(v, 300) for v in detail.get("reassessment_criteria") or []
                ][:6],
                "missing_information": [
                    _text(v, 300) for v in row.get("missing_information") or []
                ][:6],
            }
        )
    # The judgement said current and unresolved but no finding was listed: the
    # doctor is still told why, in the first call's own words and the plan's
    # language (never server prose), and the disagreement is kept as a code.
    # Only a finding that is listed as a concern answers the status: a
    # current finding the first call itself marked ABSENT is dismissed above,
    # and counting it here left an ACUTE_ACTIVATION_REVIEW with no concern
    # and no reason (E2-10).
    status_without_finding = status == CURRENT_UNRESOLVED and not any(
        _current(row) for row in acute if not _dismissed(row)
    )
    # Both directions of disagreement must reach the doctor. NONE cannot erase
    # a current finding; nor can the stronger review state silently make the
    # contradictory overall explanation internally consistent. No case-text
    # interpretation or clinical adjudication takes place here.
    finding_conflicts_with_status = status == "NONE" and any(
        _current(row) for row in acute if not _dismissed(row)
    )
    integrity_codes = []
    if status_without_finding:
        integrity_codes.append("ACUTE_STATUS_WITHOUT_FINDING")
    if finding_conflicts_with_status:
        integrity_codes.append("ACUTE_FINDING_CONFLICTS_WITH_STATUS")
    # A CONCERN WITH NO WORDS IS NAMED, NEVER SILENT (T4): the first call stated a
    # current finding but no words for it; the doctor's record says so.
    if any(not str(row.get("concern") or "").strip() for row in concerns):
        integrity_codes.append("CONCERN_WITHOUT_WORDS")
    if status_without_finding:
        concerns.append(
            {
                "rule_id": "current_acute_condition",
                "state": "PRESENT",
                "currency": CURRENT_UNRESOLVED,
                "source_ids": [],
                "concern": _text(assessment.get("disposition_reason")),
                "supporting_evidence": [],
                "urgency": "",
                "required_action": "",
                "reassessment_criteria": [],
                "missing_information": [_text(v, 300) for v in blocking_missing_facts or ()][:6],
            }
        )
    record = {
        "state": state,
        "activation_review_required": state == ACUTE_ACTIVATION_REVIEW,
        "current_acute_status": status or None,
        "integrity_codes": integrity_codes,
        "gate_disposition": str(gate_disposition or "").upper() or "PROCEED",
        "proposed_disposition": proposed or "PROCEED",
        "reason": _text(assessment.get("disposition_reason"), 1200),
        "concerns": concerns,
        "blocking_missing_facts": [_text(v, 300) for v in blocking_missing_facts or ()][:8],
        "contradictions": [_text(row.get("detail"), 400) for row in contradictions][:8],
    }
    # NEVER A LETTER-SUBSTITUTION GUESS (ledger DPB-1). This used to render any
    # Latin-dominant prose in Cyrillic on an uz-Cyrl plan, and nothing can tell
    # Uzbek Latin from English by letters: "Patient reports chest pain" became
    # "Патиент репорц чест паин", marked converted, on an acute concern. The
    # record keeps the first call's own words; the plan's language is supplied
    # by the source-bound author/verifier localization (candidate pipeline),
    # which is verified, and anything it does not verify is shown as source.
    # `target_language` and `source_bound_localization` stay accepted for
    # callers; neither rewrites text.
    record["script_converted"] = False
    return record


def safety_review_record(result_json: Mapping[str, Any] | None) -> dict[str, Any]:
    """The signed `__meta.artifact.safety_review`, or {} for plans without one."""
    meta = (result_json or {}).get("__meta") if isinstance(result_json, Mapping) else None
    artifact = meta.get("artifact") if isinstance(meta, Mapping) else None
    record = artifact.get("safety_review") if isinstance(artifact, Mapping) else None
    return dict(record) if isinstance(record, Mapping) else {}


def acute_review_decision(result_json: Mapping[str, Any] | None) -> dict[str, Any]:
    meta = (result_json or {}).get("__meta") if isinstance(result_json, Mapping) else None
    record = meta.get("acute_review") if isinstance(meta, Mapping) else None
    return dict(record) if isinstance(record, Mapping) else {}


def acute_review_awaiting_doctor(result_json: Mapping[str, Any] | None) -> bool:
    """True while an acute-flagged plan has no activation decision bound to its current content."""
    record = safety_review_record(result_json)
    if str(record.get("state") or "") != ACUTE_ACTIVATION_REVIEW:
        return False
    decision = acute_review_decision(result_json)
    if str(decision.get("decision") or "") != ACTIVATION_PERMITTED:
        return True
    # P4: the permission counts for the plan it permitted, as it was
    # (review_binding.plan_subject); any later change of that plan, or a
    # record that names no content, leaves the review awaiting the doctor.
    from app.features.plan_generation.application.review_binding import is_bound, plan_subject

    return not is_bound(decision, plan_subject(dict(result_json or {})))
