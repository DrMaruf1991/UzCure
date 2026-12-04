"""NEVER-FAIL: a stopped run is delivered to the doctor as a draft.

Owner decisions (2026-10-04, ledger/decisions.md NEVER-FAIL, DOCTOR-CONFIRMS):
"Nothing should be failed in rehab generation." A generation is completed and
confirmed only when the doctor approves it, and the doctor approves every plan.
So a run that could not finish a verified plan does not end the job: it hands
the doctor a draft that says exactly what is missing and why.

THE FUNNEL. Every stop in the pipeline - a layer whose answer was unusable
after its one retry, an invented id, a schema failure, an unusable body, a
malformed verifier envelope, every claim withheld, a registry binding gap, a
disclosure contract error, an unresolved coverage identity, an author
abstention, a clinical hold, a privacy stop, a job bound reached, a context
overflow, a second truncation - leaves `CandidatePipeline._run` as a
`CandidateOutcome` with no artifact. `CandidatePipeline.run` passes every one
through `deliver_stop_as_draft` and nowhere else. One place decides, by the
failure kind (policy/failure_policy.resolution_for):

- AWAIT_SERVICE: the cause is outside the case and this code. The outcome is
  returned untouched, the runner raises its typed code, and the job waits and
  resumes (the transient class, jobs/ai_service_wait).
- DOCTOR_DRAFT: everything else. The outcome gains a signed draft artifact.

WHAT A DRAFT HOLDS, AND WHAT IT NEVER HOLDS. The draft's body is the plan
contract's own fail-closed shape: an abstaining verdict, no phases, and an
`abstention_reason` that is the server's typed sentence in the plan's language.
No authored content that was not verified is in it - not in the body, not
anywhere in the artifact - so nothing unverified can be presented as verified.
It carries the layer-1 case facts (membership-checked quotations, labelled
unverified, `identifier` facts already quarantined) except after a privacy
stop, which projects no assessment content at all. One Doctor Attention
finding names the cause; a clinical hold keeps its own clinical findings (the
question) beside it. The doctor writes the plan in the review screen, or
starts a new generation; approval stays refused until the plan has phases,
exercises and its required sections (approval_use_case).

The privacy invariants are unchanged: this module runs after the pipeline has
stopped, sends nothing, and never reads case text.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from app.features.plan_generation.policy import failure_policy as fp

logger = logging.getLogger(__name__)

DOCTOR_DRAFT_DELIVERY = "DOCTOR_DRAFT"
DRAFT_FINDING_OUTCOME = "DOCTOR_ATTENTION"
DRAFT_ESCALATION_CODE = "generation_draft_awaiting_doctor"

# The typed causes, each a sentence in review_localization._TEXT.
MODEL_OUTPUT_UNUSABLE = "GENERATION_DRAFT_MODEL_OUTPUT_UNUSABLE"
VERIFICATION_INCOMPLETE = "GENERATION_DRAFT_VERIFICATION_INCOMPLETE"
EVIDENCE_UNAVAILABLE = "GENERATION_DRAFT_EVIDENCE_UNAVAILABLE"
CLINICAL_QUESTION = "GENERATION_DRAFT_CLINICAL_QUESTION"
PRIVACY_WITHHELD = "GENERATION_DRAFT_PRIVACY_WITHHELD"
ACUTE_UNDER_PRIVACY = "GENERATION_DRAFT_ACUTE_UNDER_PRIVACY"
REGISTRY_BINDING = "GENERATION_DRAFT_REGISTRY_BINDING"
CONTEXT_CAPACITY = "GENERATION_DRAFT_CONTEXT_CAPACITY"  # + _ASSESS / _AUTHOR / _VERIFY
OUTPUT_LIMIT = "GENERATION_DRAFT_OUTPUT_LIMIT"
JOB_LIMIT = "GENERATION_DRAFT_JOB_LIMIT"
# The step was never sent: the environment's shared AI spend authorization
# (engineering_spend_budget, a rolling 24-hour cap) refused the reservation.
# Staging 2026-10-17 11:35 (jobs bfeaf29f, 5aa1d9d1, Astra F3): the doctor read
# "processing limit (the time, the number of AI requests or the cost reserved
# for one plan)" for a job 34 s old with two of its three requests unused.
SPEND_AUTHORIZATION = "GENERATION_DRAFT_SPEND_AUTHORIZATION"
SERVICE_FAULT = "GENERATION_DRAFT_SERVICE_FAULT"
# EXACTLY THREE PAID CALLS, NO RETRY (owner, 2026-10-09): one of the three
# requests reached the AI service and failed or timed out. It is not bought
# again after a wait; the doctor is told exactly that.
AI_REQUEST_FAILED = "GENERATION_DRAFT_AI_REQUEST_FAILED"
# B2B d18: a plan incomplete once refused content is removed, delivered as its
# verified remainder (only SUPPORTED leaves) for the doctor to complete.
PLAN_INCOMPLETE = "GENERATION_DRAFT_PLAN_INCOMPLETE"
# A job bound spent while the job was held for a cause outside the case
# (held_cause): the hold, not the bound, is what the doctor is told.
SOURCE_PERMISSION = "GENERATION_DRAFT_SOURCE_PERMISSION"
SERVICE_UNAVAILABLE = "GENERATION_DRAFT_SERVICE_UNAVAILABLE"

DRAFT_CAUSES = frozenset(
    {
        MODEL_OUTPUT_UNUSABLE,
        VERIFICATION_INCOMPLETE,
        EVIDENCE_UNAVAILABLE,
        CLINICAL_QUESTION,
        PRIVACY_WITHHELD,
        ACUTE_UNDER_PRIVACY,
        REGISTRY_BINDING,
        CONTEXT_CAPACITY + "_ASSESS",
        CONTEXT_CAPACITY + "_AUTHOR",
        CONTEXT_CAPACITY + "_VERIFY",
        OUTPUT_LIMIT,
        JOB_LIMIT,
        SPEND_AUTHORIZATION,
        SERVICE_FAULT,
        PLAN_INCOMPLETE,
        SOURCE_PERMISSION,
        SERVICE_UNAVAILABLE,
        AI_REQUEST_FAILED,
    }
)

# THE HOLD THAT SPENT THE JOB'S BOUND IS THE CAUSE (staging job 05d9d0e9,
# 2026-10-09). Waits for a cause outside the case run inside the one immutable
# submission deadline (jobs/ai_service_wait). When an attempt then meets a job
# bound before it gets past the step that held it, the bound is the hold's
# symptom: the draft used to say "processing limit" (failure llm_timeout) for a
# job that had only ever waited for source permission. Wait codes exactly as
# ai_service_wait records them; a code not here (a timeout, the request cap, a
# restart, a contract change) is this job's own bound and stays JOB_LIMIT.
HOLD_CAUSE_BY_CODE: dict[str, str] = {
    "SOURCE_PERMISSION_REQUIRED": SOURCE_PERMISSION,
    "PROVIDER_RATE_LIMIT": SERVICE_UNAVAILABLE,
    "PROVIDER_5XX": SERVICE_UNAVAILABLE,
    "PROVIDER_UNAVAILABLE": SERVICE_UNAVAILABLE,
    "LLM_UPSTREAM_ERROR": SERVICE_UNAVAILABLE,
    "PROVIDER_AUTH_FAILURE": SERVICE_UNAVAILABLE,
    "PROVIDER_QUOTA_EXHAUSTED": SERVICE_UNAVAILABLE,
    "PROVIDER_REQUEST_INVALID": SERVICE_UNAVAILABLE,
    "PROVIDER_NOT_CONFIGURED": SERVICE_UNAVAILABLE,
    "EVIDENCE_SOURCE_UNREACHABLE": SERVICE_UNAVAILABLE,
    "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_SOURCE_UNREACHABLE": SERVICE_UNAVAILABLE,
    "REGISTRY_SOURCE_UNREACHABLE": SERVICE_UNAVAILABLE,
    "CANDIDATE_TECHNICAL_FAILURE:REGISTRY_SOURCE_UNREACHABLE": SERVICE_UNAVAILABLE,
    "CANDIDATE_TECHNICAL_FAILURE:PROVIDER_UNAVAILABLE": SERVICE_UNAVAILABLE,
    "DATABASE_UNAVAILABLE": SERVICE_UNAVAILABLE,
}

_K = fp.FailureKind
_CAUSE_BY_KIND: dict[fp.FailureKind, str] = {
    _K.INVALID_JSON: MODEL_OUTPUT_UNUSABLE,
    _K.MISSING_REQUIRED_FIELDS: MODEL_OUTPUT_UNUSABLE,
    _K.UNKNOWN_ID_REFERENCED: MODEL_OUTPUT_UNUSABLE,
    _K.VERIFIER_OMITTED_CLAIM: VERIFICATION_INCOMPLETE,
    _K.CLAIM_UNVERIFIED: VERIFICATION_INCOMPLETE,
    _K.REPAIR_FAILED: VERIFICATION_INCOMPLETE,
    _K.ARTIFACT_LINEAGE_UNAVAILABLE: VERIFICATION_INCOMPLETE,
    _K.EVIDENCE_UNAVAILABLE: EVIDENCE_UNAVAILABLE,
    _K.AUTHOR_ABSTAINED: CLINICAL_QUESTION,
    _K.ACUTE_RISK_UNRESOLVED: CLINICAL_QUESTION,
    _K.REQUIRED_FACT_MISSING: CLINICAL_QUESTION,
    _K.UNKNOWN_PRIVACY_CLASSIFICATION: PRIVACY_WITHHELD,
    _K.SOURCE_PREPARATION_UNRESOLVED: PRIVACY_WITHHELD,
    _K.REGISTRY_BINDING_MISSING: REGISTRY_BINDING,
    _K.REGISTRY_POOL_EMPTY: REGISTRY_BINDING,
    _K.CONTEXT_CAPACITY: CONTEXT_CAPACITY,
    _K.OUTPUT_TRUNCATED: OUTPUT_LIMIT,
    _K.POLICY_BUNDLE_UNUSABLE: SERVICE_FAULT,
    _K.UNCLASSIFIED_TECHNICAL_FAILURE: SERVICE_FAULT,
    _K.TECHNICAL_RECOVERY_EXHAUSTED: JOB_LIMIT,
}

# A local runtime failure with one of these codes is the service's own fault
# (a missing dependency, an unprocessable completed response, a request refused
# before the network): an operator repairs it. Without a code it is source
# preparation refusing to send a source it could not separate (privacy).
_SERVICE_FAULT_CODES = frozenset(
    {
        "LLM_POSTPROCESSING_ERROR",
        "LLM_RUNTIME_DEPENDENCY_MISSING",
        "UNLEDGERED_DISPATCH",
        "LOGICAL_CALL_CONTRACT_REFUSED",
    }
)

_LAYERS = ("assess", "author", "verify")


def _stopped(outcome: Any) -> bool:
    return outcome.artifact is None or outcome.disposition != "PROCEED"


def _technical_code(outcome: Any) -> str:
    return str((outcome.technical_failure or {}).get("code") or "")


def _shared_authorization_refused(outcome: Any) -> bool:
    """The spend cap that stopped the run was the environment's shared authorization
    (engineering_spend_budget.EngineeringSpendRefused in the recorded cause chain),
    not this plan's own cost reservation."""
    causes = (outcome.technical_failure or {}).get("causes") or []
    return any(isinstance(c, Mapping) and c.get("error_type") == "EngineeringSpendRefused" for c in causes)


def resolution(outcome: Any) -> str | None:
    """None for a run that finished; else AWAIT_SERVICE or DOCTOR_DRAFT."""
    if not _stopped(outcome):
        return None
    from app.features.plan_generation.jobs.ai_service_wait import stop_alert_code

    if stop_alert_code(_technical_code(outcome)) is not None:
        # OWNER CONTRACT (2026-10-10): no credit, a refused key, an invalid
        # model - the run is returned untouched, the runner raises its code and
        # the worker fails the job at once (never an empty draft persisted
        # `succeeded`, never a wait). Staging job 61560468.
        return fp.AWAIT_SERVICE
    decided = fp.resolution_for(outcome.failure, _technical_code(outcome))
    if decided == fp.AWAIT_SERVICE and _paid_call_failed(outcome):
        # A wait could only end in buying the failed stage again, which the
        # three-call contract refuses: the job ends now, with this cause.
        return fp.DOCTOR_DRAFT
    return decided


def _paid_call_failed(outcome: Any) -> bool:
    return bool(getattr(outcome, "paid_call_failed", None))


def _is_privacy_stop(outcome: Any) -> bool:
    from .candidate_runner import _is_restrictive_stop

    return _is_restrictive_stop(outcome) or outcome.failure in {
        _K.SOURCE_PREPARATION_UNRESOLVED.value
    } or (outcome.failure == _K.LOCAL_RUNTIME_FAILURE.value and not _technical_code(outcome))


def _layer(outcome: Any, overflow: Mapping[str, Any] | None) -> str:
    """Which of the three layers the run stopped in (`prepare` before layer 1)."""
    if _technical_code(outcome) == "VERIFICATION_CAPACITY_EXCEEDED":
        return "verify"
    stage = str((overflow or {}).get("stage") or "")
    if not stage:
        failed = [call.logical_stage for call in outcome.calls if call.logical_stage]
        stage = failed[-1] if failed else ""
    if not stage and outcome.logical_stages:
        stage = outcome.logical_stages[-1]
    for layer in _LAYERS:
        if layer in stage:
            return layer
    if "repair" in stage or "recheck" in stage:
        return "verify"
    return "prepare"


def draft_cause(outcome: Any) -> str:
    """The one typed cause the doctor is told."""
    acute = "ACUTE_SIGNAL_PRESENT" in {
        str(f.get("rule_kind") or f.get("kind") or "") for f in outcome.findings
    }
    if _is_privacy_stop(outcome):
        return ACUTE_UNDER_PRIVACY if acute else PRIVACY_WITHHELD
    code = _technical_code(outcome)
    if _paid_call_failed(outcome) and fp.resolution_for(outcome.failure, code) == fp.AWAIT_SERVICE:
        return AI_REQUEST_FAILED
    if code == "GENERATION_SPEND_CAP_REACHED" and _shared_authorization_refused(outcome):
        return SPEND_AUTHORIZATION
    if code in {"PHYSICAL_CALL_CAP_REACHED", "GENERATION_SPEND_CAP_REACHED", "GENERATION_DEADLINE_REACHED"}:
        return JOB_LIMIT
    if code == "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND":
        return EVIDENCE_UNAVAILABLE
    if outcome.failure == _K.LOCAL_RUNTIME_FAILURE.value:
        return SERVICE_FAULT
    if outcome.failure is None or (
        outcome.disposition in {"HOLD", "BLOCK"}
        and outcome.failure not in {kind.value for kind in _CAUSE_BY_KIND}
    ):
        # A gate HOLD/BLOCK with no technical kind is the case's clinical question.
        return CLINICAL_QUESTION
    try:
        return _CAUSE_BY_KIND[fp.FailureKind(outcome.failure)]
    except (KeyError, ValueError):
        return SERVICE_FAULT


def held_cause(outcome: Any, cause: str, held_for: Mapping[str, Any] | None) -> tuple[str, dict[str, Any] | None]:
    """The cause after the job's hold: (cause, the hold applied or None).

    Only a job bound (JOB_LIMIT) is re-attributed, and only to a hold this
    attempt did not get past: an attempt that reached a later step than the
    one the hold stopped at met its bound on its own work.
    """
    if cause != JOB_LIMIT or not isinstance(held_for, Mapping):
        return cause, None
    code = str(held_for.get("code") or "").strip().upper()
    held = HOLD_CAUSE_BY_CODE.get(code)
    if held is None:
        return cause, None
    from app.features.plan_generation.domain.progress_steps import PROGRESS_STEPS

    stopped_at = str(held_for.get("stopped_at_step") or "")
    if stopped_at in PROGRESS_STEPS:
        limit = PROGRESS_STEPS.index(stopped_at)
        reached = [PROGRESS_STEPS.index(step) for step in getattr(outcome, "reached_steps", ()) or ()
                   if step in PROGRESS_STEPS]
        if reached and max(reached) > limit:
            return cause, None
    authority = held_for.get("authority")
    return held, {
        "code": code,
        "stopped_at_step": stopped_at or None,
        "waits": int(held_for.get("waits") or 0),
        # Which permission was missing (codes only; the operator's record).
        **({"authority": dict(authority)} if isinstance(authority, Mapping) and authority else {}),
    }


# EVERY CAUSE HAS ONE VERDICT CLASS, decided here. The verdict is the first
# word the doctor's queue, badge and review tile read. A stop whose cause lies
# in the service used to fall through to `insufficient_information` ("the case
# lacks data required to prescribe safely"), a statement about the patient that
# was false (staging 05d9d0e9: openFDA refused for want of a permission grant).
# Only the case's own clinical question may carry a patient-information
# verdict; an empty evidence search is evidence_unavailable; everything else
# is technical_interruption. A cause added without a class fails
# tests/unit/test_no_technical_stop_is_a_patient_information_verdict.py.
TECHNICAL_VERDICT = "technical_interruption"
_VERDICT_BY_CAUSE: dict[str, str] = {
    CLINICAL_QUESTION: "insufficient_information",  # or the author's own (below)
    ACUTE_UNDER_PRIVACY: "insufficient_information",  # the acute signal: assess first
    EVIDENCE_UNAVAILABLE: "evidence_unavailable",  # searched, nothing usable came back
    MODEL_OUTPUT_UNUSABLE: TECHNICAL_VERDICT,
    VERIFICATION_INCOMPLETE: TECHNICAL_VERDICT,
    PRIVACY_WITHHELD: TECHNICAL_VERDICT,
    REGISTRY_BINDING: TECHNICAL_VERDICT,
    CONTEXT_CAPACITY + "_ASSESS": TECHNICAL_VERDICT,
    CONTEXT_CAPACITY + "_AUTHOR": TECHNICAL_VERDICT,
    CONTEXT_CAPACITY + "_VERIFY": TECHNICAL_VERDICT,
    OUTPUT_LIMIT: TECHNICAL_VERDICT,
    JOB_LIMIT: TECHNICAL_VERDICT,
    SPEND_AUTHORIZATION: TECHNICAL_VERDICT,
    SERVICE_FAULT: TECHNICAL_VERDICT,
    SOURCE_PERMISSION: TECHNICAL_VERDICT,
    SERVICE_UNAVAILABLE: TECHNICAL_VERDICT,
    # One of the three paid requests failed at the provider: the service's
    # fault, never a statement about the patient.
    AI_REQUEST_FAILED: TECHNICAL_VERDICT,
}


def is_technical_cause(cause: str) -> bool:
    """A cause in the service (an unclassified one included), never the case's
    own question, an empty evidence search, or a verified remainder."""
    return _VERDICT_BY_CAUSE.get(cause, TECHNICAL_VERDICT) == TECHNICAL_VERDICT and cause != PLAN_INCOMPLETE


def draft_outcome(cause: str) -> str:
    """The typed terminal outcome of a draft (application/generation_outcome):
    a cause in the service is a technical stop; the case's own question, an
    empty evidence search or a verified remainder is an incomplete draft the
    doctor completes."""
    from .generation_outcome import DRAFT_INCOMPLETE, STOPPED_TECHNICAL

    return STOPPED_TECHNICAL if is_technical_cause(cause) else DRAFT_INCOMPLETE


def _verdict(outcome: Any, cause: str) -> str:
    """The plan contract's fail-closed verdict for a body with no phases."""
    if cause != CLINICAL_QUESTION:
        # Unclassified (never expected: the test pins the table to DRAFT_CAUSES)
        # is technical: the server never invents a claim about the patient.
        return _VERDICT_BY_CAUSE.get(cause, TECHNICAL_VERDICT)
    if cause == CLINICAL_QUESTION:
        # The author's own abstaining verdict is kept (OM-54: evidence_unavailable
        # over a non-empty pack is the author's clinical abstention).
        for finding in outcome.findings:
            detail = str(finding.get("detail") or "")
            if finding.get("kind") != _K.AUTHOR_ABSTAINED.value:
                continue
            for verdict in ("contraindicated", "evidence_unavailable"):
                if f"({verdict})" in detail:
                    return verdict
    return "insufficient_information"


def documented_condition(case_facts: Any) -> str:
    """The case's own words for the condition this rehabilitation addresses.

    The verbatim source quotes (quotation-checked) of the facts ASSESS classified
    `index_condition`, in case order, each once. The classification is the model's
    reading of the case (fact_categories); nothing here reads the words. Empty when
    the run assessed none (NEW-1: a stop draft used to erase it).
    """
    quotes: list[str] = []
    for fact in case_facts or ():
        if not isinstance(fact, Mapping) or fact.get("category") != "index_condition":
            continue
        quote = str(fact.get("source_quote") or "").strip()
        if quote and quote not in quotes:
            quotes.append(quote)
    return "; ".join(quotes)


def empty_draft_body(*, verdict: str, reason: str, language: str, diagnosis: str = "") -> dict[str, Any]:
    """The plan contract's fail-closed shape: valid, no phases, no generated content.

    Every section is empty; the doctor writes them. The verdict abstains, so
    `GeneratedPlan` keeps the phases empty and approval refuses the draft until
    the doctor's edit gives it a plan (approval_use_case._result_abstains).
    `diagnosis` is the documented condition the run had assessed
    (documented_condition), never a generated statement.
    """
    from .llm_functions import SERVER_PLAN_ACTIONS

    return {
        "verdict": verdict,
        "decision": "caution",
        "abstention_reason": reason,
        "output_language": language,
        "plan_metadata": {
            "patient_name": "",
            "patient_id": "",
            "diagnosis_short": diagnosis,
            "start_date": None,
            "post_discharge_cap_weeks": 0,
            "post_discharge_note": "",
        },
        "phases": [],
        "medication_schedule": [],
        "drug_interactions": [],
        "diet_plan": {
            "tailored_for": [],
            "recommended_foods": [],
            "foods_to_avoid": [],
            "supplements": [],
            "additional_recommendations": [],
        },
        "safety_alerts": [],
        "actions": dict(SERVER_PLAN_ACTIONS),
        "claim_provenance": [],
        "reassessment": [],
        "uncertainty": [],
        "omitted_sections": [],
    }


def deliver_stop_as_draft(
    outcome: Any,
    *,
    target_language: str,
    subject: Mapping[str, Any] | None,
    policy_version: str | None,
    policy_hash: str | None,
    held_for: Mapping[str, Any] | None = None,
) -> Any:
    """THE FUNNEL. A stopped run that waits is returned as it is; any other
    stopped run gains a signed doctor draft. A finished run is untouched.

    `held_for`: the job's durable hold (jobs/ai_service_wait.latest_hold), so a
    bound the hold spent is reported as the hold (held_cause)."""
    if resolution(outcome) != fp.DOCTOR_DRAFT:
        return outcome

    from .candidate_runner import clinical_context_assessment
    from .pipeline.plan_body import artifact_signature
    from .review_localization import finding_detail

    privacy = _is_privacy_stop(outcome)
    overflow = getattr(outcome, "context_overflow", None) or None
    layer = _layer(outcome, overflow)
    cause, hold = held_cause(outcome, draft_cause(outcome), held_for)
    if cause == CONTEXT_CAPACITY:
        cause = f"{CONTEXT_CAPACITY}_{(layer if layer in _LAYERS else 'assess').upper()}"
    finding: dict[str, Any] = {
        "kind": cause.lower(),
        "outcome": DRAFT_FINDING_OUTCOME,
        "stage": layer,
        # The REAL first cause: a bound the hold spent is the hold's symptom,
        # so the hold's code is named, never `llm_timeout` (staging bbc6df55:
        # the one model call finished in 38 s; the deadline was spent waiting).
        "stopped_kind": (hold["code"].lower() if hold is not None else None)
        or outcome.failure or outcome.disposition,
        "detail": "",
    }
    if hold is not None:
        finding["held_for_code"] = hold["code"]
    if overflow:
        finding["input_tokens"] = int(overflow.get("input_tokens") or 0)
        finding["limit_tokens"] = int(overflow.get("limit_tokens") or 0)
    reason = finding_detail({**finding, "kind": cause}, target_language) or finding_detail(
        {**finding, "kind": cause}, "en"
    )
    finding["detail"] = finding_detail({**finding, "kind": cause}, "en") or cause
    if cause == CLINICAL_QUESTION and outcome.failure == _K.AUTHOR_ABSTAINED.value:
        # The author's own reason is the clinical question: its words, in the
        # plan's language, named as the plan's (not verified, not a claim).
        presentation = outcome.assessment_presentation or {}
        said = str(presentation.get("disposition_reason") or "").strip()
        if said:
            finding["subject"] = said[:500]
            finding["subject_source"] = "plan"

    stopped_findings = list(outcome.findings)
    if privacy:
        # A privacy stop projects no assessment content: not a subject, not a
        # detail, not a fact. Only the typed cause reaches the plan.
        delivered_findings = [finding]
        case_facts: list[dict[str, Any]] = []
    else:
        # The stop's own technical record (schema messages, ids) is the
        # operator's, kept in the artifact; the doctor gets the typed cause and
        # every clinical or disclosure finding the run had already raised.
        delivered_findings = [finding] + [
            row for row in stopped_findings if str(row.get("outcome") or "") != "TECHNICAL_FAILURE"
        ]
        case_facts = list(outcome.case_facts)

    clinical_question = None
    if cause == CLINICAL_QUESTION and not privacy:
        clinical_question = clinical_context_assessment(outcome)

    safety_review = dict(outcome.safety_review or {})
    if cause == ACUTE_UNDER_PRIVACY:
        # The acute signal is never hidden behind the privacy stop (R1): the
        # draft carries the activation review with no assessment content.
        safety_review = {"state": "ACUTE_ACTIVATION_REVIEW", "concerns": [], "source": "privacy_stop"}

    body = empty_draft_body(
        verdict=_verdict(outcome, cause), reason=reason or cause, language=target_language,
        # A privacy stop carries no case facts, so it names no condition.
        diagnosis=documented_condition(case_facts),
    )
    stop_record = {
        "cause": cause,
        "outcome": draft_outcome(cause),
        "stage": layer,
        "disposition": outcome.disposition,
        "failure": hold["code"].lower() if hold is not None else outcome.failure,
        **({"bound_failure": outcome.failure} if hold is not None else {}),
        "technical_code": _technical_code(outcome) or None,
        **({"held_for": hold} if hold is not None else {}),
        **({"context_overflow": dict(overflow)} if overflow else {}),
    }
    artifact: dict[str, Any] = {
        "delivery": DOCTOR_DRAFT_DELIVERY,
        "draft": stop_record,
        # The disposition the run truly reached: a draft never claims PROCEED,
        # so the full-artifact delivery check (`may_deliver`) refuses it as is;
        # what reaches a patient is the plan the doctor writes and approves.
        "disposition": outcome.disposition,
        "failure": outcome.failure,
        "subject": dict(subject or {}),
        "policy_version": policy_version,
        "policy_hash": policy_hash,
        "target_language": target_language,
        "plan": body,
        "statements": [],
        "verdicts": [],
        "doctor_review_proposals": {},
        "requires_verification_findings_review": False,
        "evidence_pack": [],
        "evidence_query_audit": [] if privacy else list(outcome.evidence_query_audit),
        "evidence_need_routing": [] if privacy else list(outcome.evidence_need_routing),
        "safety_domain_audit": [] if privacy else list(outcome.safety_domain_audit),
        "withheld": list(outcome.withheld_paths),
        "model_authored_exercises": [],
        "progress_phases": outcome.phases(),
        "media_bindings": [],
        "disclosed_absences": [] if privacy else list(outcome.disclosed_absences),
        "disclosure_provenance": [],
        "availability_notices": list(outcome.availability_notices),
        "source_preparation_redactions": list(outcome.source_preparation_redactions),
        **({"case_input": dict(outcome.case_input)} if getattr(outcome, "case_input", None) else {}),
        "gates": [] if privacy else list(outcome.gates),
        "timeline": {},
        "exercise_drafts": {},
        "safety_awaiting_doctor": {},
        "safety_review": safety_review,
        "draft_findings": delivered_findings,
        "draft_case_facts": case_facts,
        **({"clinical_question": clinical_question} if clinical_question is not None else {}),
        # The record of the stop itself, for the operator. Privacy: kinds only.
        "stop_findings": (
            [{"kind": str(f.get("rule_kind") or f.get("kind") or "")} for f in stopped_findings]
            if privacy
            else stopped_findings
        ),
        "approval_state": "AWAITING_DOCTOR_REVIEW",
    }
    artifact["artifact_signature"] = artifact_signature(artifact)
    outcome.artifact = artifact
    outcome.safety_review = safety_review
    if cause == SERVICE_FAULT:
        from .operator_alert import operator_alert

        operator_alert(
            "GENERATION_SERVICE_FAULT",
            stage=layer,
            kind=str(outcome.failure or ""),
            technical_code=_technical_code(outcome) or "none",
        )
    logger.info(
        "candidate_generation_delivered_as_draft cause=%s stage=%s disposition=%s failure=%s held_for=%s",
        cause,
        layer,
        outcome.disposition,
        outcome.failure,
        (hold or {}).get("code") or "none",
    )
    return outcome


def typed_texts(artifact: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """The draft body's server-typed sentences by path, in every plan language.

    The body's one sentence is the typed cause (`abstention_reason`), written
    from the cause's code; the four languages are the same reviewed copy
    (review_localization._TEXT). A verified remainder (PLAN_INCOMPLETE) carries
    no typed reason: its texts are authored and presented like a plan's.
    """
    from .plan_presentations import LANGUAGES
    from .review_localization import finding_detail

    cause = str((artifact.get("draft") or {}).get("cause") or "")
    if not cause or cause == PLAN_INCOMPLETE:
        return {}
    first = next(
        (row for row in artifact.get("draft_findings") or [] if str(row.get("kind") or "").upper() == cause),
        {},
    )
    copy = {lang: finding_detail({**first, "kind": cause}, lang) or "" for lang in LANGUAGES}
    if not all(copy.values()):
        return {}
    typed = {"abstention_reason": copy}
    # The documented condition (NEW-1) is the case's own record, quoted verbatim like
    # its facts: every presentation shows it as written, nothing translates it.
    diagnosis = str(((artifact.get("plan") or {}).get("plan_metadata") or {}).get("diagnosis_short") or "")
    if diagnosis and diagnosis == documented_condition(artifact.get("draft_case_facts")):
        typed["plan_metadata.diagnosis_short"] = {lang: diagnosis for lang in LANGUAGES}
    return typed


def is_doctor_draft(artifact: Mapping[str, Any] | None) -> bool:
    return isinstance(artifact, Mapping) and artifact.get("delivery") == DOCTOR_DRAFT_DELIVERY
