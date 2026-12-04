"""ONE GATE CLASS PER FINDING, AND ONE PREDICATE FOR WHAT BLOCKS APPROVAL.

THE MINIMUM SAFETY LAYER (owner, 2026-10-07 / 2026-10-11): only a genuine
patient-safety risk named in the case blocks approval, as ONE decision per
concern; missing details are editable fields; engine process states are never
doctor tasks.

Before this module, three places decided "does this finding block approval":
``findings.reconcile_dispositions`` (every verification finding whenever the
plan-level flag ``requires_verification_findings_review`` was set, and that
flag was set by ANY evidence gap), ``approval_readiness._undecided_critical_findings``
and ``plan_writer`` (the flag again). Staging hip plan 092c21f0: 21 blocking
tasks, 32 of 36 required findings graded PROCEED / DOCTOR_ATTENTION / ungraded
by the engine itself, and the one acute concern decided five times.

Each finding now carries a ``gate`` assigned when it is emitted
(``candidate_runner.c4_findings``) and a ``concern``:

    safety_decision  the engine graded the finding as stopping the plan
                     (outcome HOLD or BLOCK), or it is an acute signal the
                     first call did not dismiss, or a case-wide restriction the
                     patient's exercise cards do not carry. It needs the
                     doctor's decision.
    editable_field   it is about plan content the doctor edits in place
                     (its path addresses a plan leaf): approving the plan
                     confirms the content as shown.
    record           everything else: an audit record (an evidence gap, a
                     label lookup, a withheld claim, a quotation repair) shown
                     to the doctor, never a task.

``concern`` groups the findings that are ONE patient-safety concern. The
layer-1 gate's records of the case's safety state (the rule kinds the gate
decides from the case, the model's proposed hold, the review state the plan was
generated under) are one concern, ``case_safety``. When the plan carries the
acute activation review (``__meta.artifact.safety_review.state ==
ACUTE_ACTIVATION_REVIEW``) that review IS the decision on the concern: the
doctor permits activation or rejects once, and the gate's records are its
evidence, never separate decisions.

Rows stored before the gate existed (no ``gate`` key) are classified on read by
the same function, so a stored job projects exactly as a new one.

Functional contract only: machine codes, the engine's own outcome grade and the
claim path's structure. No clinical text is read, no keyword, no threshold.
"""

from __future__ import annotations

from typing import Any, Mapping

SAFETY_DECISION = "safety_decision"
EDITABLE_FIELD = "editable_field"
RECORD = "record"
GATE_CLASSES: tuple[str, ...] = (SAFETY_DECISION, EDITABLE_FIELD, RECORD)

CASE_SAFETY_CONCERN = "case_safety"
ACUTE_ACTIVATION_REVIEW = "ACUTE_ACTIVATION_REVIEW"

# The engine's grades that stop a plan (policy/bundle DISPOSITIONS HOLD, BLOCK).
STOPPING_OUTCOMES = frozenset({"HOLD", "BLOCK"})
# An acute signal the first call did not dismiss is a safety decision whatever
# grade the policy bundle gave it (C7-3: an UNCERTAIN acute signal on a
# DOCTOR_ATTENTION plan was approved with no decision, staging 561aa188).
ACUTE_SIGNAL_CODES = frozenset({"ACUTE_SIGNAL_PRESENT"})
# A restriction the case gives for all of the patient's activity that no delivered
# alert carries to the patient's exercise cards (CON, application/case_restrictions):
# a patient-safety risk named in the case, decided once whatever its grade.
# Measured 2026-10-11 on the release: graded DOCTOR_ATTENTION it classified as a
# record, so a plan approved with the cards silent on the surgeon's precautions.
UNDELIVERED_RESTRICTION_CODES = frozenset({"CASE_RESTRICTION_NOT_BOUND"})
SAFETY_DECISION_CODES = ACUTE_SIGNAL_CODES | UNDELIVERED_RESTRICTION_CODES
# The layer-1 gate's records of the case's safety state: the rule kinds layer 1
# decides from the case, the model's own proposed hold, and the review state the
# plan was generated under. Policy rule kinds, not clinical vocabulary.
CASE_SAFETY_CODES = frozenset(
    {
        "ACUTE_SIGNAL_PRESENT",
        "ACUTE_RISK_UNRESOLVED",
        "REQUIRED_FACT_MISSING",
        "FACT_CONTRADICTION",
        "MODEL_PROPOSED_DISPOSITION",
        "CLINICAL_SAFETY_REVIEW",
    }
)
# Plan sections a doctor edits in place (domain/entities.GeneratedPlan). A
# finding whose path addresses one of them is about content on the screen.
PLAN_CONTENT_ROOTS = frozenset(
    {
        "plan_metadata",
        "phases",
        "medication_schedule",
        "drug_interactions",
        "diet_plan",
        "safety_alerts",
        "goals",
        "reassessment",
    }
)


def _root(path: Any) -> str:
    text = str(path or "")
    for sep in (".", "[", ":"):
        text = text.split(sep, 1)[0]
    return text


def classify_finding(code: Any, outcome: Any, claim_path: Any, *, delivered: bool = True) -> str:
    """The gate class of one finding, from its code, the engine's grade and its path.

    ``delivered`` is False for a finding about content the engine removed from
    the plan (a withheld exercise): there is nothing on the screen to edit, so
    it is a record of the removal unless its grade stops the plan.
    """
    code = str(code or "").upper()
    if str(outcome or "").upper() in STOPPING_OUTCOMES or code in SAFETY_DECISION_CODES:
        return SAFETY_DECISION
    if delivered and _root(claim_path) in PLAN_CONTENT_ROOTS:
        return EDITABLE_FIELD
    return RECORD


# A finding that is the engine's own record of a review item the queue already
# carries (the programme length the verifier did not accept, the disclosures
# delivered as the server's sentence) is the same concern as that item, never a
# second task beside it.
TIMELINE_CONCERN = "timeline"
DISCLOSURE_CONCERN = "disclosure"
_ITEM_RECORD_CONCERNS = {
    "TIMELINE_AWAITING_DOCTOR": TIMELINE_CONCERN,
    "DISCLOSURE_AWAITING_DOCTOR": DISCLOSURE_CONCERN,
}


def concern_of(code: Any) -> str:
    """The concern a finding belongs to: one queue item, one decision at most, per concern."""
    code = str(code or "").upper()
    if code in CASE_SAFETY_CODES:
        return CASE_SAFETY_CONCERN
    return _ITEM_RECORD_CONCERNS.get(code) or f"code:{code}"


def finding_gate(row: Mapping[str, Any]) -> str:
    """The stored gate of a finding row, or its classification for a row stored before it."""
    stored = str(row.get("gate") or "")
    if stored in GATE_CLASSES:
        return stored
    return classify_finding(row.get("code"), row.get("outcome"), row.get("claim_path"))


def finding_concern(row: Mapping[str, Any]) -> str:
    return str(row.get("concern") or "") or concern_of(row.get("code"))


def acute_review_decides_case_safety(result: Mapping[str, Any] | None) -> bool:
    """True when the plan's one acute activation review is the case-safety decision."""
    meta = (result or {}).get("__meta") if isinstance(result, Mapping) else None
    artifact = meta.get("artifact") if isinstance(meta, Mapping) else None
    review = artifact.get("safety_review") if isinstance(artifact, Mapping) else None
    return isinstance(review, Mapping) and str(review.get("state") or "") == ACUTE_ACTIVATION_REVIEW


def decided_by_acute_review(row: Mapping[str, Any], result: Mapping[str, Any] | None) -> bool:
    """A case-safety record whose decision is the plan's acute activation review."""
    return finding_concern(row) == CASE_SAFETY_CONCERN and acute_review_decides_case_safety(result)


def needs_decision(row: Mapping[str, Any], result: Mapping[str, Any] | None) -> bool:
    """THE predicate: this finding row blocks approval until the doctor decides it.

    Read by reconcile_dispositions (approval and the plan writer) and, through
    the blockers it produces, by approval_readiness and the review queue.
    """
    return finding_gate(row) == SAFETY_DECISION and not decided_by_acute_review(row, result)
