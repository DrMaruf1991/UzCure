"""Run the three layers where the worker already runs a generation.

The worker knows one shape: it calls something that returns a
`GenerationOutcome` carrying a `GeneratedPlan`, some token counts and a verdict,
and it persists that. Everything downstream — the ledger, the job row, the
doctor's screen, the patient's plan — is built on it.

So the candidate does not get its own worker, its own persistence or its own
screen. It produces the same outcome the incumbent produces, and the worker
cannot tell which one ran. That is what makes this a replacement rather than a
second system running alongside the first.

WHAT IS DELIBERATELY NOT HERE. No retry, no fallback to the incumbent, no
partial delivery. A run that holds returns a hold, and the worker reports it the
way it reports any other. A three-layer pipeline that quietly falls back to a
sixteen-stage one when it stumbles would be both pipelines at once, and nobody
would ever find out which one wrote the plan in front of them.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Mapping, Sequence

from app.features.plan_generation.application.safety_review import ACUTE_ACTIVATION_REVIEW
from app.features.plan_generation.application.candidate_pipeline import (
    DOCTOR_COMPLETABLE_SECTIONS,
    CandidateOutcome,
    build_candidate_pipeline,
)
from app.features.plan_generation.application.ports import GenerationOutcome
from app.features.plan_generation.domain.entities import GeneratedPlan, PlanFinding
from app.features.plan_generation.domain.errors import (
    ClinicalContextNeedsInput,
    LLMUpstreamError,
    SafetyVerdictBlocked,
)
from app.features.plan_generation.domain.findings import finding_id
from app.features.plan_generation.domain.finding_subjects import item_key
from app.features.plan_generation.domain.entities import CaseFact
from app.features.plan_generation.policy.failure_policy import FailureKind

logger = logging.getLogger(__name__)

# These codes originate in the deterministic gate, not in model-authored
# subject/detail/policy-id fields. Plain job errors and audit messages may carry
# only this vocabulary; complete findings stay in the encrypted forensic trace.
_PUBLIC_FINDING_CODES = frozenset(
    {
        "REQUIRED_FACT_MISSING",
        "FACT_SUPERSEDED_BY_CLINICIAN",
        "FACT_CONTRADICTION",
        "ACUTE_SIGNAL_PRESENT",
        "PRIVACY_FIELD_NOT_ALLOWED",
        "EVIDENCE_NOT_VERIFIED",
        "MODEL_PROPOSED_DISPOSITION",
        "PRIVACY_FIELD_QUARANTINED",
        "PRIVACY_RESIDUAL_IDENTIFIER",
        "fact_source_quote_recovered",
    }
) | frozenset(kind.value for kind in FailureKind)


class CandidateHeld(SafetyVerdictBlocked):
    """The three layers refused to produce a plan, and said why.

    A subclass of the verdict the worker already understands, so a hold from the
    candidate reaches the doctor through the same path as a hold from the
    incumbent — with its own code, so the record says which pipeline held.
    """


class CandidateTechnicalFailure(LLMUpstreamError):
    """A system/recovery failure makes no clinical judgment about the patient."""

    code = "CANDIDATE_TECHNICAL_FAILURE"


async def run_candidate_generation(
    *,
    llm: Any,
    evidence_retriever: Any,
    exercise_repo: Any,
    policy: Any,
    case_text: str,
    target_language: str,
    source_ids: list[str],
    subject: Mapping[str, Any],
    source_texts: Mapping[str, str] | None = None,
    structured: dict[str, Any] | None = None,
    provider_name: str = "openai",
    report_progress: Any = None,
    checkpoint: Any = None,
    job_deadline_monotonic: float | None = None,
    generation_deadline_monotonic: float | None = None,
    accepted_withheld_label_lines: Sequence[str] = (),
    released_label_lines: Sequence[str] = (),
) -> GenerationOutcome:
    """One generation through the three layers, in the shape the worker expects."""
    from app.features.plan_generation.application.candidate_recovery import (
        CandidateRecoveryProvider,
    )

    pipeline = build_candidate_pipeline(
        llm=CandidateRecoveryProvider(
            llm,
            checkpoint,
            job_deadline_monotonic=job_deadline_monotonic,
            generation_deadline_monotonic=generation_deadline_monotonic,
        ),
        evidence_retriever=evidence_retriever,
        exercise_repo=exercise_repo,
        policy=policy,
        provider_name=provider_name,
        generation_deadline_monotonic=generation_deadline_monotonic,
    )

    # The doctor's dial follows the layers, and the layers are what the server
    # ran. Reported before each one rather than after, so a screen shows where
    # the run IS rather than where it has been.
    outcome = await pipeline.run(
        case_text=case_text,
        target_language=target_language,
        source_ids=list(source_ids),
        source_texts=source_texts,
        structured=structured,
        subject=dict(subject),
        report_progress=report_progress,
        accepted_withheld_label_lines=tuple(accepted_withheld_label_lines),
        released_label_lines=tuple(released_label_lines),
    )
    return to_generation_outcome(outcome, target_language)


# Finding kinds that ask the doctor to do something to a named section, as
# opposed to reporting what a check found about the item there.
_DOCTOR_ACTION_FINDINGS = frozenset(
    {"SAFETY_SECTION_AWAITING_DOCTOR", "DISCLOSURE_AWAITING_DOCTOR"}
)

SAFETY_SECTION_FINDING = "safety_section_awaiting_doctor"


def blank_safety_sections(plan: Mapping[str, Any] | None) -> list[str]:
    """The doctor-completable safety sections that are empty in the delivered body."""
    body = plan if isinstance(plan, Mapping) else {}
    return sorted(section for section in DOCTOR_COMPLETABLE_SECTIONS if not (body.get(section) or ""))


def ensure_safety_section_findings(outcome: CandidateOutcome) -> list[str]:
    """FAIL-SAFE AT THE LAST DOOR: an emptied safety section always asks the doctor.

    The pipeline raises `safety_section_awaiting_doctor` where it empties a
    section, but the artifact is what the patient's plan is built from, and a
    section that is empty in it - by verification, repair, recheck or any
    later step - needs the doctor's attention whatever emptied it. The server
    writes NO clinical text into the section: the finding, the escalation and
    the approval gate (approval_use_case._blank_required_leaves) are the whole
    answer, and the doctor fills or confirms the section. Returns the sections
    found empty.
    """
    artifact = outcome.artifact or {}
    blank = blank_safety_sections(artifact.get("plan"))
    if not blank:
        return []
    named = {
        str(path)
        for finding in outcome.findings
        if str(finding.get("kind") or "") == SAFETY_SECTION_FINDING
        for path in (finding.get("paths") or [])
    }
    missing = [section for section in blank if section not in named]
    if missing:
        outcome.findings.append(
            {
                "kind": SAFETY_SECTION_FINDING,
                "outcome": "PROCEED",
                "detail": (
                    "the delivered plan has no content in "
                    + ", ".join(missing)
                    + "; the section must be written or confirmed by the doctor before approval"
                ),
                "paths": missing,
            }
        )
    return blank


def c4_findings(findings: list[dict], target_language: str | None = None) -> list[PlanFinding]:
    """The pipeline's findings as C4 rows: one per item, a stable id, a corpus key.

    ONE ITEM IS ONE DECISION. A row is identified by the item it is about
    (`finding_subjects.item_key`), not by the check that named it: staging job
    e7df28f5 asked the doctor twice about one fact, once because its quotation
    did not match (`facts[37].source_quote`) and once because it was therefore
    not admitted (`facts[37]`). The first check to name an item states the
    cause, which is what the doctor decides on; later checks of the same item
    are its consequences. A pathless finding is identified by what it says.

    EVERY ROW NAMES ITS ITEM. `subject` is the item's own words, taken by the
    pipeline when it raised the finding (`subjects`), because only then does
    the path still index them. `detail` is the finding's own text with this
    system's claim-path lists removed. It is not otherwise scrubbed: a gate
    finding can repeat what layer 1 said about a fact, as the doctor's screen
    already does, and the plan that carries it is stored encrypted.
    """
    from .review_localization import finding_detail

    rows: dict[str, PlanFinding] = {}
    for finding in findings:
        code = str(finding.get("kind") or finding.get("rule_kind") or "finding").upper()
        detail = str(finding.get("detail") or "")
        paths = finding.get("paths") or ([finding["path"]] if finding.get("path") else [])
        subjects = finding.get("subjects") or {}
        for path in [str(p) for p in paths] or [None]:
            # A DOCTOR-ACTION FINDING IS ITS OWN DECISION. The item rule above
            # folds every check of one path into the first finding that named
            # it, and `unverified_claims_withheld` names an emptied section
            # before `safety_section_awaiting_doctor` does, so the row that
            # told the doctor to WRITE the emptied section was dropped as a
            # consequence of the withhold: 36 of 39 delivered plans with an
            # emptied safety section in seven days carried no such finding
            # (staging, 2026-09-29). The finding that asks for an action is
            # keyed by its code and the section, never folded.
            if code in _DOCTOR_ACTION_FINDINGS and path is not None:
                fid = finding_id(code, path)
            else:
                fid = finding_id(
                    "item" if path is not None else code,
                    item_key(path) if path is not None else f"{detail}|{finding.get('subject') or ''}",
                )
            named = subjects.get(path) if path is not None else None
            if fid in rows:
                if named and not rows[fid].subject:
                    rows[fid] = rows[fid].model_copy(
                        update={
                            "subject": str(named.get("text") or ""),
                            "subject_source": str(named.get("source") or ""),
                        }
                    )
                continue
            rows[fid] = PlanFinding(
                finding_id=fid,
                code=code,
                # Keep the authored path above for decision identity and the
                # captured subject. Only a retained proposal's display address
                # follows list compaction in the delivered plan.
                claim_path=(finding.get("delivered_paths") or {}).get(path)
                if code == "CLINICAL_PROPOSAL_AWAITING_DOCTOR"
                else path,
                message_key=f"finding.{code}",
                detail=finding_detail(finding, target_language) or _without_paths(detail)[:500],
                subject=str((named or {}).get("text") or ""),
                subject_source=str((named or {}).get("source") or ""),
            )
    return list(rows.values())


def to_generation_outcome(outcome: CandidateOutcome, target_language: str) -> GenerationOutcome:
    """The candidate's artifact as the outcome every downstream reader knows.

    A held run raises rather than returning an empty plan. The worker's failure
    path already tells a doctor that a generation stopped and why; inventing a
    plan-shaped object with nothing in it would put a blank plan on their screen
    instead.
    """
    # A privacy or access stop comes first, whatever its disposition: this is
    # a second line of defence — the loader now refuses any bundle that maps
    # PRIVACY_FIELD_NOT_ALLOWED off BLOCK — and the stop after layer 1 ends as
    # TECHNICAL_FAILURE (R1b). It is never the reconciliation hold, which
    # writes the assessment to `result_json` / `result.hold` for the doctor to
    # answer. That is the channel privacy must win ahead of; there is no
    # successor job that re-sends the case.
    privacy_stop = _is_restrictive_stop(outcome)
    if not privacy_stop and outcome.disposition in {"HOLD", "BLOCK"}:
        # A HOLD IS A QUESTION TO THE CLINICIAN, NOT A FAILURE. The product
        # already has the state for it: `needs_clinician_input`, with the
        # reconciliation form the doctor answers and a successor job that
        # carries the answers back into layer 1. A HOLD that landed in `failed`
        # (staging job 808ea356, 2026-09-05) hid a clinical question behind an
        # error code. So is a BLOCK (C4): the gate's other BLOCK sources are
        # acute signals, contradictions, required facts and the model's own
        # proposal, and a bundle that maps one to BLOCK rather than HOLD must
        # not turn the same question into a dead end. disposition=BLOCK is kept.
        raise ClinicalContextNeedsInput(clinical_context_assessment(outcome))

    if outcome.artifact is None or outcome.disposition != "PROCEED":
        # A privacy or access stop at the gate sets no failure of its own; it
        # is reported under the privacy code wherever it stopped.
        detail = (
            FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION.value
            if privacy_stop
            else outcome.failure or outcome.disposition
        )
        logger.info(
            "candidate_generation_held disposition=%s failure=%s withheld=%d layers=%d calls=%d",
            outcome.disposition,
            outcome.failure,
            len(outcome.withheld_paths),
            len(outcome.logical_stages),
            outcome.physical_calls,
        )
        # Finding subjects, policy ids and details can quote clinical prose.
        # Never copy them into the unencrypted job error or exception chain.
        # Stable reason codes and indices locate the encrypted full finding.
        reasons = []
        for index, finding in enumerate(outcome.findings[:4]):
            code = str(finding.get("kind") or finding.get("rule_kind") or "")
            safe_code = code if code in _PUBLIC_FINDING_CODES else "REVIEW_FINDING"
            reasons.append(f"{safe_code} [finding {index + 1}]")
        acute_under_privacy = privacy_stop and "ACUTE_SIGNAL_PRESENT" in _kinds_of(outcome)
        # C4: an unclassified or disallowed privacy field is a policy or
        # configuration gap, not a clinical question, whatever disposition the
        # stop carries. It must not read "held for clinical review".
        technical = not acute_under_privacy and (
            outcome.disposition == "TECHNICAL_FAILURE" or privacy_stop
        )
        error_type = CandidateTechnicalFailure if technical else CandidateHeld
        message = (
            "Generation needs technical recovery before a plan can be reviewed."
            if technical
            else "The rehabilitation plan was held for clinical review."
        )
        failure_code = (
            f"{'CANDIDATE_TECHNICAL_FAILURE' if technical else 'CANDIDATE_HELD'}:{detail}"
        )
        if acute_under_privacy:
            # A failed CLINICAL stop, not the reconciliation hold: public reason
            # codes only, and no successor job re-sends the case.
            message = _ACUTE_UNDER_PRIVACY_TEXT
            failure_code = "CANDIDATE_HELD:ACUTE_SIGNAL_UNDER_PRIVACY_STOP"
        if technical and outcome.technical_failure:
            failure_code = outcome.technical_failure["code"]
            message = outcome.technical_failure["message"]
        held = error_type(
            message + (" Reasons: " + " | ".join(reasons) if reasons else ""),
            code=failure_code,
        )
        held.forensic_trace = {
            **candidate_safety_meta(outcome),
            "disposition": outcome.disposition,
            "failure": outcome.failure,
            "technical_failure": outcome.technical_failure,
            "findings": list(outcome.findings),
            "withheld_paths": list(outcome.withheld_paths),
            "progress_phases": outcome.phases(),
            "evidence_query_audit": list(outcome.evidence_query_audit),
            "evidence_need_routing": list(outcome.evidence_need_routing),
        }
        raise held

    review = dict((outcome.artifact or {}).get("safety_review") or {})
    acute_review = review.get("state") == ACUTE_ACTIVATION_REVIEW
    acute_concerns = list(review.get("concerns") or []) if acute_review else []
    plan = GeneratedPlan.model_validate(outcome.artifact["plan"])
    plan.output_language = target_language
    blank_sections = ensure_safety_section_findings(outcome)
    plan.findings = c4_findings(outcome.findings, target_language)
    plan.case_facts = [CaseFact.model_validate(row) for row in outcome.case_facts]
    # The pipeline stops an authored abstention before an artifact exists; this
    # is the same rule at the last door, so a plan whose own verdict says it
    # must not be acted on can never be marked actionable (Codex finding 10).
    verdict = plan.verdict if hasattr(plan.verdict, "abstains") else None
    if verdict is not None and verdict.abstains:
        if verdict.value == "evidence_unavailable":
            # C4, as in the pipeline: no usable evidence is technical and
            # retryable; the other abstentions are the author's clinical stop.
            raise CandidateTechnicalFailure(
                "Generation needs technical recovery before a plan can be reviewed.",
                code="CANDIDATE_TECHNICAL_FAILURE:evidence_unavailable",
            )
        raise CandidateHeld(
            "The rehabilitation plan was held for clinical review.",
            code=f"CANDIDATE_HELD:author_abstained:{verdict.value}",
        )

    # Exercises the catalog does not hold are a NORMAL outcome, and the worker
    # counts them so the admin review queue sees what the model authored.
    authored = len(outcome.model_authored_exercises)
    accounting = outcome.physical_call_accounting or {}
    # The author identifies who wrote the plan, including when its completed
    # response was replayed. Accounting includes failed physical attempts as
    # well as successful stages; replayed stages have zero incremental cost.
    author_calls = [
        call for call in outcome.calls if call.operation == "author_grounded_rehabilitation_plan"
    ]
    model_call = next(
        (call for call in reversed(author_calls or outcome.calls) if call.model), None
    )

    return GenerationOutcome(
        plan=plan,
        llm_input_tokens=int(accounting.get("input_tokens", outcome.input_tokens)),
        llm_output_tokens=int(accounting.get("output_tokens", outcome.output_tokens)),
        llm_cache_read_tokens=int(
            accounting.get("cache_read_tokens", sum(call.cached_tokens for call in outcome.calls))
        ),
        llm_latency_ms=int(
            accounting.get("latency_ms", sum(call.latency_ms for call in outcome.calls))
        ),
        estimated_cost_usd=float(
            accounting.get(
                "estimated_cost_usd",
                sum(call.estimated_cost_usd or 0 for call in outcome.calls if not call.replayed),
            )
        ),
        ai_suggested_exercise_count=authored,
        safety_meta={
            **candidate_safety_meta(outcome),
            "clinical_gap_disclosures": clinical_gap_disclosures(outcome),
        },
        artifact=outcome.artifact,
        llm_model=model_call.model if model_call else "",
        llm_provider=model_call.provider if model_call else "",
        verdict=str(plan.verdict.value if hasattr(plan.verdict, "value") else plan.verdict),
        is_actionable=True,
        requires_doctor_review=True,
        # An emptied safety section escalates the plan so the "review now"
        # push fires; approval_use_case._blank_required_leaves keeps it
        # unapprovable until the doctor writes or confirms the section. The
        # clinical verdict (and so plan.is_actionable) is not the server's to
        # change.
        # A plan flagged with a possible current acute condition escalates too:
        # the doctor must see it now, and approval waits for their activation
        # decision (safety_review.acute_review_awaiting_doctor).
        escalation_level="escalated" if (blank_sections or acute_concerns) else "routine",
        escalation_reasons=(
            ([{"code": SAFETY_SECTION_FINDING, "count": len(blank_sections)}] if blank_sections else [])
            + (
                [{"code": "acute_activation_review", "count": len(acute_concerns) or 1}]
                if acute_review
                else []
            )
        ),
    )


_DISCLOSED_CONFLICT_KINDS = frozenset({"FACT_CONTRADICTION", "FACT_INTERNALLY_INCONSISTENT_SOURCE"})
_POLICY_GRADE = re.compile(r";\s*policy:\s*[A-Z]+\s*$")


def clinical_gap_disclosures(outcome: CandidateOutcome) -> list[dict[str, str]]:
    """The conflicts a finished plan was generated through, for the doctor.

    A contradiction the policy grades PROCEED is disclosed, not dropped: the
    review screen renders these rows under "Clinical context needing review",
    and approving is where the doctor settles them. Clinical text, so it lives
    in the encrypted result only -- never in `candidate_safety_meta`, which is
    PHI-free and also rides on held results.
    """
    if outcome.artifact is not None and "disclosure_provenance" in outcome.artifact:
        return [
            {"text": row["text"]}
            for row in outcome.disclosure_provenance
            if row["source_kind"] == "assessment_conflict"
        ]

    from .clinical_hold_presentation import clinician_finding

    rows = []
    for raw in outcome.findings:
        finding = clinician_finding(raw)
        if (
            str(finding.get("rule_kind") or finding.get("kind") or "")
            not in _DISCLOSED_CONFLICT_KINDS
        ):
            continue
        subject = str(finding.get("subject") or "").strip()
        detail = _POLICY_GRADE.sub("", str(finding.get("detail") or "")).strip()
        rows.append({"text": f"{subject}: {detail}" if subject else detail})
    return rows


_CLAIM_PATH = re.compile(r"\b[a-z_]+(?:\.\d+|\.[a-z_]+)+\b")


def _without_paths(detail: str) -> str:
    """The finding's detail with claim paths removed: the doctor keeps the
    clinical sentence (an abstention reason, a contradiction) and loses only
    this system's internal addresses."""
    text = detail or ""
    # A bracketed list that holds claim paths goes as a whole, quotes and all.
    text = re.sub(
        r"\[[^\]]*\]",
        lambda m: "" if _CLAIM_PATH.search(m.group(0)) else m.group(0),
        text,
    )
    text = _CLAIM_PATH.sub("", text)
    # The label that introduced the list ("paths:", "at:") has nothing left to introduce.
    text = re.sub(r"[;,]?\s*\b(?:paths?|at)\s*:?\s*$", "", text)
    return re.sub(r"\s{2,}", " ", text).strip(" :;,")


def _is_restrictive_kind(kind: str) -> bool:
    """A privacy or access stop, not a disclosure: its explanation must not
    project assessment content into clinical details. Matched by prefix, so a
    privacy kind added later is restrictive without anyone listing it here.
    PRIVACY_FIELD_QUARANTINED is the one disclosure: facts were withheld
    downstream and the run went on."""
    return kind.startswith("AUTHORIZATION_") or (
        kind.startswith("PRIVACY_") and kind != "PRIVACY_FIELD_QUARANTINED"
    )


def _kinds_of(outcome: CandidateOutcome) -> set[str]:
    return {
        str(finding.get("rule_kind") or finding.get("kind") or "") for finding in outcome.findings
    }


def _is_restrictive_stop(outcome: CandidateOutcome) -> bool:
    """A privacy or access stop: a restrictive finding, or the privacy failure."""
    return outcome.failure == FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION.value or any(
        _is_restrictive_kind(kind) for kind in _kinds_of(outcome)
    )


# R1: an acute-danger signal is never hidden behind a privacy stop. Fixed system
# text only: the reconciliation hold would write the assessment to
# `result_json` / `result.hold` for the doctor to answer, which is what the
# privacy stop forbids.
_ACUTE_UNDER_PRIVACY_TEXT = (
    "An acute-danger signal in this case needs clinical assessment before rehabilitation. "
    "A privacy stop withheld its details from this record."
)


def clinical_context_assessment(outcome: CandidateOutcome) -> dict[str, Any]:
    """The HOLD as the reconciliation artifact the doctor's screen renders.

    Every item is derived from the gate's findings — rule kinds, the model's
    named rule ids and contradiction kinds, policy dispositions — never from
    case text. The fields are the ones `progression-outcome.ts` reads:
    required_clinician_inputs, clinical_data_conflicts, uncertainty.
    """
    from .clinical_hold_presentation import clinician_finding, public_clinical_assessment

    if outcome.assessment_presentation is not None:
        return _typed_assessment_hold(outcome)

    required: list[str] = []
    conflicts: list[str] = []
    uncertain: list[str] = []
    for issue in outcome.verification_issues:
        verdict = issue.get("verdict")
        label = str(issue.get("label") or "Draft item")
        if verdict == "INSUFFICIENT_INFORMATION":
            explanation = "The supplied facts or evidence do not establish this prescription."
        elif verdict == "CONTRADICTED":
            explanation = "Verification found conflicting support for this draft item."
        else:
            explanation = "This draft item did not pass independent verification."
        clarification = str(issue.get("requested_clarification") or "").strip()
        required.append(
            f"{label}: {explanation}"
            + (f" Verifier request: {clarification}" if clarification else "")
        )
    for raw_finding in outcome.findings:
        finding = clinician_finding(raw_finding)
        kind = str(finding.get("rule_kind") or finding.get("kind") or "")
        subject = str(finding.get("subject") or "").strip()
        detail = str(finding.get("detail") or "").strip()
        if kind == "FACT_CONTRADICTION":
            conflicts.append(f"{subject}: {detail}" if subject else detail)
            required.append(
                f"Resolve the contradiction about {subject or 'the record'} and state the current value."
            )
        elif kind == "ACUTE_SIGNAL_PRESENT":
            if "UNCERTAIN" in detail.upper():
                uncertain.append(f"{subject}: {detail}")
                required.append(
                    f"Confirm whether {subject} is present now, and its current status."
                )
            else:
                required.append(
                    f"Acute signal reported: {subject}. Confirm it is assessed and managed before rehabilitation."
                )
        elif kind in {"REQUIRED_FACT_MISSING", "required_fact_missing", "acute_risk_unresolved"}:
            required.append(detail or f"Provide the missing information ({subject or kind}).")
        elif kind == "MODEL_PROPOSED_DISPOSITION":
            required.append(f"The assessment proposed {subject}: {detail}")
        elif kind:
            # The model's own reason survives (an author's abstention names the
            # contraindication it saw); only claim paths are removed.
            said = _without_paths(detail)
            uncertain.append(
                f"{kind.replace('_', ' ')}: {subject or ''} {said}".replace("  ", " ").strip(": ")
            )
    if not required:
        required.append(
            "The assessment held the case for clinical review; confirm the current clinical context."
        )
    return public_clinical_assessment(
        {
            "artifact_type": "clinical_context_assessment",
            "verdict": "insufficient_information",
            "is_actionable": False,
            "escalation_level": "escalated",
            "escalation_reasons": [{"code": outcome.failure or "candidate_hold"}],
            "block_reason": "clinical_context_requires_clinician_input",
            "ready": False,
            "required_clinician_inputs": required,
            "clinical_data_conflicts": conflicts,
            "uncertainty": uncertain
            + [f"Not stated in the record: {item}" for item in outcome.disclosed_absences],
            "disclosed_absences": list(outcome.disclosed_absences),
            "gates": list(outcome.gates),
            "context_trim": dict(outcome.context_trim),
            "verification_issues": list(outcome.verification_issues),
            "evidence_query_audit": list(outcome.evidence_query_audit),
            "evidence_need_routing": list(outcome.evidence_need_routing),
            "clinical_hold_details": [detail.as_dict() for detail in outcome.clinical_hold_details],
            # PHI-free provenance of the hold itself.
            **candidate_safety_meta(outcome),
            "disposition": outcome.disposition,
            "failure": outcome.failure,
            "findings": list(outcome.findings),
            "withheld_paths": list(outcome.withheld_paths),
            "progress_phases": outcome.phases(),
        },
        project_findings=False,
    )


# C4: the findings that ask the doctor a clinical question, as (code, the web
# corpus key that renders it). Everything else a held run found stays in
# `findings` for the operator.
_HOLD_REASONS: dict[str, tuple[str, str]] = {
    "ACUTE_SIGNAL_PRESENT": ("acute_signal_present", "prog.held.acuteSignalPresent"),
    "acute_risk_unresolved": ("acute_risk_unresolved", "prog.held.acuteRiskUnresolved"),
    "REQUIRED_FACT_MISSING": ("required_fact_missing", "prog.held.requiredFactMissing"),
    "required_fact_missing": ("required_fact_missing", "prog.held.requiredFactMissing"),
    "FACT_CONTRADICTION": ("fact_contradiction", "prog.held.factContradiction"),
    "MODEL_PROPOSED_DISPOSITION": (
        "model_proposed_disposition",
        "prog.held.modelProposedDisposition",
    ),
    "author_abstained": ("author_abstained", "prog.held.authorAbstained"),
}


def _typed_assessment_hold(outcome: CandidateOutcome) -> dict[str, Any]:
    """New assessments supply prose; the UI supplies only typed state labels.

    No English wrapper becomes part of a clinical question. Original policy
    findings stay explicit provenance, and no second call is made on a hold.
    This presentation never decides whether the run holds or may proceed.
    """
    presentation = outcome.assessment_presentation or {}
    required = list(presentation.get("required_clinician_inputs") or [])
    reason = str(presentation.get("disposition_reason") or "").strip()
    if reason:
        required.append(reason)
    conflicts = list(presentation.get("clinical_data_conflicts") or [])
    uncertainty = list(presentation.get("uncertainty") or []) + list(outcome.disclosed_absences)
    reasons = []
    for finding in outcome.findings:
        kind = str(finding.get("rule_kind") or finding.get("kind") or "")
        known = _HOLD_REASONS.get(kind)
        if known is None:
            continue
        if kind == "FACT_CONTRADICTION":
            details = conflicts
        elif kind in {"MODEL_PROPOSED_DISPOSITION", "author_abstained"}:
            details = [reason] if reason else []
        elif kind in {"REQUIRED_FACT_MISSING", "required_fact_missing"}:
            details = list(presentation.get("required_clinician_inputs") or [])
        else:
            # Acute concern/action prose already lives in source-bound
            # clinical_hold_details; a policy rule ID is not clinical prose.
            details = []
        for detail in details or [""]:
            row = {"code": known[0], "message_key": known[1], "detail": detail}
            if row not in reasons:
                reasons.append(row)
    # WHAT INDEPENDENT VERIFICATION REFUSED, ONE REASON PER ITEM. This path
    # returned only the assessment's own questions, so the verifier's
    # rejections (outcome.verification_issues) were retrieved and then dropped
    # here: the doctor was held without being told which items to fix. Each
    # is a typed reason the screen words in the doctor's language; the detail
    # is the item's own text in the plan's language, never an English wrapper.
    for issue in outcome.verification_issues:
        codes = {str(code) for code in issue.get("reason_codes") or []}
        verdict = str(issue.get("verdict") or "")
        if "INTERVENTION_SUPPORTED_BUT_DOSE_NOT_ENTAILED" in codes:
            message_key = "prog.held.verificationDose"
        elif verdict == "CONTRADICTED":
            message_key = "prog.held.verificationContradicted"
        elif verdict == "INSUFFICIENT_INFORMATION":
            message_key = "prog.held.verificationInsufficient"
        else:
            message_key = "prog.held.verificationUnsupported"
        row = {
            "code": "verification_issue",
            "message_key": message_key,
            "detail": str(issue.get("subject") or ""),
            "claim_path": str(issue.get("claim_path") or ""),
        }
        if row not in reasons:
            reasons.append(row)
    if not reasons:
        reasons = [
            {
                "code": "clinician_input_required",
                "message_key": "prog.held.clinicianInputRequired",
                "detail": "",
            }
        ]
    return {
        "artifact_type": "clinical_context_assessment",
        "presentation_format": "typed_assessment/1",
        "output_language": presentation.get("output_language"),
        "presentation_verification": "not_independently_verified",
        "verdict": "insufficient_information",
        "is_actionable": False,
        "escalation_level": "escalated",
        "escalation_reasons": [{"code": outcome.failure or "candidate_hold"}],
        "block_reason": "clinical_context_requires_clinician_input",
        "ready": False,
        "required_clinician_inputs": required,
        "clinical_data_conflicts": conflicts,
        "uncertainty": uncertainty,
        "disclosed_absences": list(outcome.disclosed_absences),
        "hold": {"kind": "clinical", "reasons": reasons},
        "clinical_hold_details": [detail.as_dict() for detail in outcome.clinical_hold_details],
        **candidate_safety_meta(outcome),
        "disposition": outcome.disposition,
        "failure": outcome.failure,
        "findings": list(outcome.findings),
        "source_provenance": {"kind": "original_gate_findings", "findings": list(outcome.findings)},
        "withheld_paths": list(outcome.withheld_paths),
        "progress_phases": outcome.phases(),
    }


def c4_hold(assessment: Mapping[str, Any]) -> dict[str, Any]:
    """C4's `result.hold`, projected from a stored clinical-context assessment.

    One reason per finding that asks the doctor a clinical question. `detail`
    is text this same response already carries. For FACT_CONTRADICTION and an
    UNCERTAIN acute signal it is verbatim what `clinical_context_assessment`
    renders into `clinical_data_conflicts` / `uncertainty`. For
    REQUIRED_FACT_MISSING and a PRESENT acute signal only one half of
    `subject: detail` is rendered there — but both halves are already in this
    response's `findings`, so nothing new reaches the doctor. An abstention's
    claim paths are removed. A record without such findings (the incumbent's
    hold) gives one reason per clinician request it carries, under its
    escalation code. The job record is doctor-scoped and never patient-facing;
    nothing here is logged.
    """
    from .clinical_hold_presentation import clinician_finding, clinician_text

    if assessment.get("presentation_format") == "typed_assessment/1":
        return dict(assessment["hold"])

    reasons: list[dict[str, str]] = []
    for finding in assessment.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        finding = clinician_finding(finding)
        known = _HOLD_REASONS.get(str(finding.get("rule_kind") or finding.get("kind") or ""))
        if known is None:
            continue
        subject = str(finding.get("subject") or "").strip()
        detail = str(finding.get("detail") or "").strip()
        if known[0] == "author_abstained":
            detail = _without_paths(detail)
        row = {
            "code": known[0],
            "message_key": known[1],
            "detail": clinician_text(f"{subject}: {detail}" if subject else detail),
        }
        if row not in reasons:
            reasons.append(row)
    if not reasons:
        codes = [
            str(row.get("code") or "")
            for row in assessment.get("escalation_reasons") or []
            if isinstance(row, dict)
        ]
        code = next((code for code in codes if code), "") or str(
            assessment.get("reason") or "clinician_input_required"
        )
        requests = [
            str(item).strip()
            for item in assessment.get("required_clinician_inputs") or []
            if str(item).strip()
        ]
        reasons = [
            {
                "code": code,
                "message_key": "prog.held.clinicianInputRequired",
                "detail": clinician_text(request),
            }
            for request in requests or [""]
        ]
    return {"kind": "clinical", "reasons": reasons}


def _finding_kinds(outcome: CandidateOutcome) -> dict[str, int]:
    """Every finding kind this run raised, counted, with its reason code.

    The code matters as much as the kind. A slipped quotation is realigned or
    dropped without a call; knowing it was SOURCE_QUOTE_MISMATCH rather than
    SOURCE_QUOTE_UNKNOWN_SOURCE is what says whether layer 1 quoted badly or
    cited a source it was never given. Both are stable identifiers; the detail can quote the case and stays
    in the encrypted forensic trace.
    """
    counts: dict[str, int] = {}
    for finding in outcome.findings:
        kind = str(finding.get("kind") or finding.get("rule_kind") or "").strip()
        if not kind:
            continue
        code = str(finding.get("code") or "").strip()
        key = f"{kind}:{code}" if code else kind
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def candidate_safety_meta(outcome: CandidateOutcome) -> dict[str, Any]:
    """What the doctor and the operator need to know about how this was made.

    Everything here is PHI-free: counts, paths, states and the policy identity.
    The claims themselves live in the artifact.
    """
    dispatches = [row for row in outcome.evidence_query_audit if row.get("kind") == "pubmed_dispatch"]
    # A search fans out into ESearch/ESummary/EFetch and transient retries.
    # Stable attempt ids avoid double counting a checkpoint shared by queries.
    ncbi_attempts = {
        attempt["request_id"]: attempt
        for row in dispatches
        for attempt in row.get("http_requests", [])
        if isinstance(attempt, dict) and attempt.get("request_id")
    }
    return {
        "pipeline": "three-layer",
        "logical_layers": list(outcome.logical_stages),
        "physical_calls": outcome.physical_calls,
        "replayed_calls": sum(call.replayed for call in outcome.calls),
        "physical_call_accounting": outcome.physical_call_accounting,
        # Named, with their stage, model, outcome and the seconds they cost.
        "aborted_attempts": list(outcome.aborted_attempts),
        # Durable recovery can replay earlier layers without another dispatch.
        # These counters describe this execution; the job ledger spans workers.
        "physical_call_accounting_scope": "execution_attempt",
        "whole_job_usage_source": "job.stage_usage",
        "complexity_class": outcome.complexity_class,
        "budget_drivers": list(outcome.budget_drivers),
        "evidence_pack_size": outcome.evidence_pack_size,
        "evidence_retrievals": outcome.evidence_retrievals,
        # WHICH QUERIES RAN, AND WHAT THEY RETURNED. Recorded on the outcome
        # since it was written and carried only on the HOLD payload, so a
        # SUCCEEDED run's evidence trail could not be inspected at all:
        # production job 28bcc48c returned zero audit rows for six retrievals,
        # which makes "was retrieval minimum sufficient, and were any queries
        # duplicated" unanswerable for every plan that worked. Same shape as
        # `findings` and `self_report`: computed, stored, never delivered.
        "evidence_query_audit": list(outcome.evidence_query_audit),
            "evidence_need_routing": list(outcome.evidence_need_routing),
        "evidence_ncbi_http_requests": len(ncbi_attempts),
        "evidence_ncbi_http_retries": sum(attempt.get("attempt", 1) > 1 for attempt in ncbi_attempts.values()),
        "evidence_ncbi_http_429s": sum(attempt.get("http_status") == 429 for attempt in ncbi_attempts.values()),
        "evidence_ncbi_http_accounting_complete": all("http_requests" in row for row in dispatches),
        "evidence_ncbi_http_accounting_scope": "recorded_retrieval_audit_including_checkpoints",
        "registry_offered": outcome.registry_offered,
        # THE REQUEST AND THE ANSWER behind every exercise in the plan: what
        # layer 1 asked the catalogue for, and which rows it offered. Closed
        # vocabulary, clinical concept words and registry ids; no case text.
        "registry_targeting": dict(outcome.registry_targeting),
        "registry_pool_ids": list(outcome.registry_pool_ids)[:80],
        "privacy_quarantined": list(outcome.privacy_quarantined),
        # Reason per withheld path (admission:<rule> or verdict:<kind>[codes]).
        # Paths and codes only, never case text.
        "withheld_reasons": dict(list(outcome.withheld_reasons.items())[:200]),
        # An exercise the catalog did not hold is authored and kept; naming them
        # is how the catalog learns what it is missing.
        "model_authored_exercises": list(outcome.model_authored_exercises),
        "withheld_paths": list(outcome.withheld_paths),
        "repaired_paths": list(outcome.repaired_paths),
        "repair_used": outcome.repair_used,
        # THE RUN STATES ITS OWN CONDITION: the gate decisions with their
        # reasons and paths, and the absences layer 1 disclosed instead of
        # holding on. Paths, codes and short phrases; never case text.
        "gates": list(outcome.gates),
        # WHY THE RUN DID WHAT IT DID, in kinds. `findings` carries the reasons
        # and reaches the payload only when a run is held; a succeeded run that
        # spent a recovery call recorded the call in `routing` and nothing about
        # what it recovered from (jobs 3a3808e0, 80bcda3f, 2026-09-06). Kinds
        # are stable identifiers; the details can quote the case and stay in the
        # encrypted forensic trace.
        "finding_kinds": _finding_kinds(outcome),
        # WHERE THE TIME WENT, per segment, on one clock: the provider legs, the
        # evidence and registry retrievals, the deterministic kernel, and the
        # remainder named as a remainder.
        "segment_seconds": dict(outcome.segment_seconds),
        "wall_seconds": outcome.wall_seconds,
        # What the verifier was sent and what was withheld as unusable to it.
        "context_trim": dict(outcome.context_trim),
        "routing": dict(outcome.routing_meta),
        "registry_names_rebound": list(outcome.registry_names_rebound)[:40],
        "disclosed_absences": list(outcome.disclosed_absences),
        "disclosure_provenance": list(outcome.disclosure_provenance),
        "availability_notices": list(outcome.availability_notices),
        "source_preparation_notices": ([{
            "code": "SOURCE_PREPARATION_REDACTION",
            "redactions": list(outcome.source_preparation_redactions),
        }] if outcome.source_preparation_redactions else []),
        # The doctor's attestation that these patient-label lines hold no
        # identifier, so they were sent as written. Audit record; not a gate.
        "source_preparation_attested_lines": int(getattr(outcome, "attested_label_lines", 0) or 0),
        "media_bindings": list(outcome.media_bindings),
        "artifact_signature": (outcome.artifact or {}).get("artifact_signature"),
        "policy_version": outcome.policy_version or (outcome.artifact or {}).get("policy_version"),
        "policy_hash": outcome.policy_hash or (outcome.artifact or {}).get("policy_hash"),
        "progress_phases": (outcome.artifact or {}).get("progress_phases"),
    }
