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

import json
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
    source_segments: Sequence[Any] | None = None,
    structured: dict[str, Any] | None = None,
    provider_name: str = "openai",
    report_progress: Any = None,
    checkpoint: Any = None,
    job_deadline_monotonic: float | None = None,
    generation_deadline_monotonic: float | None = None,
    accepted_withheld_label_lines: Sequence[str] = (),
    released_label_lines: Sequence[str] = (),
    source_occurrence_review: Mapping[str, Any] | None = None,
    known_identifiers: Sequence[str] = (),
    documents_not_attached: Sequence[int] = (),
    presentation_contract_version: str | None = None,
    media_admission: Any = None,
    held_for: Mapping[str, Any] | None = None,
    language_from_case: bool = False,
    generation_strategy: str | None = None,
    publish_acute_recognition: Any = None,
    uzcure_v4: Any = None,
    presentation_languages: Sequence[str] = (),
) -> GenerationOutcome:
    """One generation through the three layers, in the shape the worker expects.

    `publish_acute_recognition` is the worker's durable publication of the first
    call's acute judgement, called before any later request (ACUTE-IMMEDIATE).

    `media_admission` is the worker's native-media admission for the final
    binding stage (infrastructure/native_plan_media.py); without it no reviewed
    registry video is attached and each states its reason.
    """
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
        media_admission=media_admission,
        uzcure_v4=uzcure_v4,
    )

    # The doctor's dial follows the layers, and the layers are what the server
    # ran. Reported before each one rather than after, so a screen shows where
    # the run IS rather than where it has been.
    outcome = await pipeline.run(
        case_text=case_text,
        target_language=target_language,
        source_ids=list(source_ids),
        source_texts=source_texts,
        source_segments=source_segments,
        structured=structured,
        subject=dict(subject),
        report_progress=report_progress,
        accepted_withheld_label_lines=tuple(accepted_withheld_label_lines),
        released_label_lines=tuple(released_label_lines),
        source_occurrence_review=source_occurrence_review,
        known_identifiers=tuple(known_identifiers),
        documents_not_attached=tuple(documents_not_attached),
        presentation_contract_version=presentation_contract_version,
        held_for=held_for,
        language_from_case=language_from_case,
        presentation_languages=presentation_languages,
        generation_strategy=generation_strategy,
        publish_acute_recognition=publish_acute_recognition,
    )
    return to_generation_outcome(outcome, target_language)


# Finding kinds that ask the doctor to do something to a named section, as
# opposed to reporting what a check found about the item there.
_DOCTOR_ACTION_FINDINGS = frozenset(
    # VERIFICATION_DISSENT: a second verifier refused content that is kept on
    # the first verdict. Folded into an earlier finding of the same item, the
    # one disagreement the doctor must weigh would vanish again (LM-10).
    # AI_EXERCISE_REGISTRY_REVIEW: the doctor's decision on an authored
    # exercise (RG-3) must not fold into another check of the same exercise.
    # REGISTRY_*_NOT_RECORDED: an exercise whose registry row never recorded its
    # contraindications or precautions (audit 2026-10-06, P6). Folded into an
    # earlier check of the same exercise, "unknown, not none" would vanish.
    # EXTERNAL_EVIDENCE_GAP: one acknowledged decision per unread source
    # (application/evidence_gaps), never folded into another check.
    # REGISTRY_PROCEDURE_ADAPTED / REGISTRY_INSTRUCTION_CONFLICT_UNRESOLVED: the sentences of a reviewed procedure
    # this exercise changes, or that stand disputed, are their own record, never folded into another check.
    {"EXTERNAL_EVIDENCE_GAP", "REGISTRY_PROCEDURE_ADAPTED", "REGISTRY_INSTRUCTION_CONFLICT_UNRESOLVED",
     "SAFETY_SECTION_AWAITING_DOCTOR", "DISCLOSURE_AWAITING_DOCTOR", "EXERCISE_DOSE_AWAITING_DOCTOR",
     "EXERCISE_INSTRUCTION_AWAITING_DOCTOR",
     "VERIFICATION_DISSENT", "AI_EXERCISE_REGISTRY_REVIEW", "PHASE_EXERCISES_AWAITING_DOCTOR",
     "REGISTRY_SAFETY_METADATA_NOT_RECORDED", "REGISTRY_CONTRAINDICATIONS_NOT_RECORDED",
     "REGISTRY_PRECAUTIONS_NOT_RECORDED", "REGISTRY_SAFETY_METADATA_UNREVIEWED",
     "REGISTRY_EXERCISE_OTHER_CONDITIONS",
     "REGISTRY_GAP_LIBRARY_ROWS_FOUND", "REGISTRY_DECISION_NOT_DELIVERED",
     # PHASE_LENGTH_NOT_STATED (E5): one row per phase whose length nobody stated. Folded into the
     # timeline record's row of the same path, the doctor would not see which phase it is.
     "PHASE_LENGTH_NOT_STATED",
     # MEDICATION_NOT_ADDRESSED (RC-1b, preview job fc0f71f6, 2026-11-10): "add the medicine to the schedule or
     # record why not" is the doctor's action on each recorded medicine the plan does not address. Its paths are
     # the medicines' fact ids, and MEDICATION_PAIRS_NOT_ASSESSED names the same fact ids one statement earlier:
     # folded into it, the row vanished, and a plan delivered without any of the patient's eight medicines showed
     # the doctor nothing about them.
     "MEDICATION_NOT_ADDRESSED",
     # MEDICATION_IDENTITY_UNRESOLVED (owner directive "medication integrity", 2026-11-10): one decision per schedule
     # row whose medicine is not established as the documented medicine cited for it; never folded into another check.
     "MEDICATION_IDENTITY_UNRESOLVED",
     # A phase stated to prescribe no exercise (Fable Q1): one row per phase, the doctor's decision or confirmation.
     "PHASE_PRESCRIBES_NO_EXERCISE", "SCHEDULED_PHASE_PRESCRIBES_NO_EXERCISE",
     # A concern the independent verification raised on an item it kept (application/verifier_concerns, audit
     # 2026-11-23 S0): folded into an earlier check of the same item, the verifier's sentence would vanish again.
     "VERIFIER_CONCERN", "VERIFIER_ACUTE_CONCERN"}
)

# Records that are their own row on their path although they ask nothing: folded into an earlier check of the same
# item they would vanish. MEDICATION_IDENTIFIED_BY_READING (R6, Fable Q4 2026-11-13): the doctor is shown, for each
# medication row the record's reading identified, the case's written name and the name it was read as.
_OWN_RECORD_FINDINGS = frozenset({"MEDICATION_IDENTIFIED_BY_READING"})
_VERIFIER_CONCERN_CODES = frozenset({"VERIFIER_CONCERN", "VERIFIER_ACUTE_CONCERN"})
from .doctor_draft import DRAFT_CAUSES as _DRAFT_CAUSES  # noqa: E402 - doctor_draft imports no runner symbol at load

# Finding kinds whose row carries the closed-vocabulary receipt (`reason`) the
# pipeline recorded: an exercise need without an exercise states why its
# external search gave nothing usable (EXT, principle P3); an exercise awaiting
# its dose states what is missing, the amount, the cadence or both (CAD); a
# phase awaiting its exercises states whether the author listed none (Fable Q1);
# a failed AI step's draft states that it keeps a partial plan (Fable Q2).
# Every draft cause carries its receipt too: partial_draft (Fable Q2) or kept_draft (RC-36), so the stored row
# is re-told in each reader language with the sentence of what that draft holds.
_RECEIPT_FINDINGS = frozenset({"REGISTRY_GAP_EXERCISE_WITHHELD", "EXERCISE_DOSE_AWAITING_DOCTOR",
                               "REGISTRY_ADAPTATION_NOT_ADMITTED", "PHASE_EXERCISES_AWAITING_DOCTOR",
                               "GENERATION_DRAFT_AI_REQUEST_FAILED"}) | _DRAFT_CAUSES


def _quoted_words(finding: Mapping[str, Any], code: str, path: str | None) -> list[str] | None:
    """The stored words a typed row quotes: the row's reviewed sentences, or the verifier's missing-domain text
    (the typed `detail` replaces it, and the plan row has nowhere else to carry it: SR-07)."""
    if code in ("DOMAIN_POSSIBLY_MISSING", "VERIFIER_CONCERN", "VERIFIER_ACUTE_CONCERN"):
        return [str(finding.get("detail") or "")] if str(finding.get("detail") or "").strip() else None
    by_path = [str(text) for text in (finding.get("quoted_by_path") or {}).get(path) or [] if text]
    if by_path:
        return by_path
    # The documented medicine a medication row may be (G4, Antigravity carbon1 / Astra round three 2026-11-10): its
    # name exactly as the case writes it, never translated - the doctor decides on the case's own words.
    return _case_words(finding, path)


def _case_words(finding: Mapping[str, Any], path: str | None) -> list[str] | None:
    names = finding.get("candidate_names")
    if isinstance(names, Mapping):
        return [str(name) for name in names.get(path) or [] if str(name or "").strip()] or None
    return None


def _quoted_from_case(finding: Mapping[str, Any], code: str, path: str | None) -> bool:
    """True when the row's quoted words are the case's own wording (the candidate medicine's name), so the reader is
    told they are quoted from the case - never called an English-only note (Astra round four N1)."""
    words = _quoted_words(finding, code, path)
    return bool(words) and words == _case_words(finding, path)


def _row_source_ids(finding: Mapping[str, Any], path: str | None) -> list[str] | None:
    """The sources a stored row names: for a medication row, ITS documenting facts and candidate medicines (per row,
    never another row's - G4: 7 of 8 stored identity rows named no documented medicine); else the flat list."""
    facts, candidates = finding.get("fact_ids"), finding.get("candidate_medicine_ids")
    if isinstance(facts, Mapping) or isinstance(candidates, Mapping):
        own = [*((facts or {}).get(path) or [] if isinstance(facts, Mapping) else []),
               *((candidates or {}).get(path) or [] if isinstance(candidates, Mapping) else [])]
        return list(dict.fromkeys(str(value) for value in own if str(value or "").strip())) or None
    return [str(value) for value in finding.get("source_ids") or []] or None

SAFETY_SECTION_FINDING = "safety_section_awaiting_doctor"
PHASE_LENGTH_FINDING = "phase_length_not_stated"


def ensure_phase_length_findings(outcome: CandidateOutcome) -> list[str]:
    """EVERY PHASE WITHOUT A USABLE LENGTH IS NAMED TO THE DOCTOR (E5, 2026-10-27).

    The structural check (plan_body.validate_plan_body) reads phase 0 only, because a phase-1 length the
    delivery cannot read stops delivery (plan_writer) and activation (approval_readiness). A later phase
    with no number, an unreadable span or a range ("2-4 weeks", V-05) was stored as unknown and named to
    nobody. The reader is delivery's own on the canonical master (patient_projection), so the paths named
    here are exactly the lengths the patient's record will hold as unknown. The finding informs; its gate
    is an editable field (domain/review_gate.classify_finding), never an approval blocker: whether approval
    should wait for every phase length is an owner decision pending since 2026-10-21
    (tests/unit/test_approvable_means_deliverable_for_phase_lengths.py). Returns the named paths.
    """
    from .patient_projection import missing_canonical_phase_lengths
    from .review_localization import finding_detail

    artifact = outcome.artifact or {}
    plan = artifact.get("plan") if isinstance(artifact.get("plan"), Mapping) else None
    missing = missing_canonical_phase_lengths(dict(plan)) if plan is not None else []
    named = {
        str(path)
        for finding in outcome.findings
        if str(finding.get("kind") or "") == PHASE_LENGTH_FINDING
        for path in (finding.get("paths") or [])
    }
    unnamed = [path for path in missing if path not in named]
    if unnamed:
        outcome.findings.append(
            {
                "kind": PHASE_LENGTH_FINDING,
                "outcome": "PROCEED",
                "detail": finding_detail({"kind": PHASE_LENGTH_FINDING}, "en") or PHASE_LENGTH_FINDING,
                "paths": unnamed,
            }
        )
    return missing


def removes_content(code: str) -> bool:
    """A finding that records the engine REMOVED content from the plan (root FIT-4).

    The server's withhold findings are named `<what>_WITHHELD` (the
    pipeline's own finding vocabulary: registry_exercise_need_unbound_withheld,
    unverified_claims_withheld, unverifiable_facts_withheld, ...). A removal is
    never a consequence of an earlier check of the same item: folded into the
    first finding on the path, staging stroke bdd24020 told the doctor
    "instructions or demonstration missing" about an exercise the engine had
    withheld, and the withhold itself never reached the doctor (hip 092c21f0
    and stroke: unverifiable_facts_withheld; stroke: both registry withholds).
    """
    return str(code or "").upper().endswith("_WITHHELD")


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


def delivered_evidence_gaps(artifact: Mapping[str, Any] | None, findings: Sequence[PlanFinding]) -> list:
    """The plan's evidence gaps, each with the finding the doctor acknowledges it by.

    The canonical rows are the signed artifact's (application/evidence_gaps);
    this adds `finding_id`, so the review screen shows each gap beside the one
    decision approval requires for it. A timed-out question is acknowledged on
    its evidence-window finding (the question's own path).
    """
    from app.features.plan_generation.domain.entities import EvidenceGap

    by_path = {str(row.claim_path): row for row in findings if row.claim_path}
    out = []
    for gap in (artifact or {}).get("evidence_gaps") or []:
        if not isinstance(gap, Mapping):
            continue
        path = gap["query_id"] if gap.get("reason") == "timeout" else gap.get("gap_id")
        row = by_path.get(str(path or ""))
        out.append(EvidenceGap.model_validate({
            **{key: gap.get(key) for key in (
                "gap_id", "domain", "source", "source_dataset", "reason", "scope", "query_id",
                "affected_kind", "affected_items", "clinician_verification_required")},
            "finding_id": row.finding_id if row is not None else None,
            "finding_code": row.code if row is not None else None,
        }))
    return out


def _on_the_plan(finding: Mapping[str, Any], path: Any, occurrence: str, delivered: Any, plan: Any, recorded: Any) -> bool:
    """A conflict's item is on the delivered plan. `path` is authored: its row is found by identity, else through the
    run's record of where authored paths went. With neither, nothing proves it was removed, so it stays a decision."""
    from app.features.plan_generation.domain.plan_rows import _value_at, row_path

    if plan is None:
        return True
    if occurrence and delivered is not None:
        row = delivered.get(occurrence)
        return row is not None and _value_at(plan, row + str(path)[len(row_path(path) or str(path)):]) not in (None, "", [], {})
    moved = finding.get("delivered_paths") or {}
    leaf = moved.get(path) if path in moved else recorded.get(path) if isinstance(recorded, Mapping) else None
    if leaf is None:
        return not isinstance(recorded, Mapping)
    return _value_at(plan, str(leaf)) not in (None, "", [], {})


def c4_findings(
    findings: list[dict], target_language: str | None = None, delivered_plan: Mapping[str, Any] | None = None,
    artifact: Mapping[str, Any] | None = None,
) -> list[PlanFinding]:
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
    from app.features.plan_generation.domain.plan_rows import _value_at, occurrence_paths, row_path
    from app.features.plan_generation.domain.review_gate import (
        DISPLAY_ADDRESSED_CODES,
        SAFETY_DECISION,
        classify_finding,
        concern_of,
        unresolved_conflict,
    )

    # V5, 4.1: the delivered plan's row occurrences; a finding about an
    # occurrence that is not among them is about a row the plan does not deliver.
    delivered = occurrence_paths(delivered_plan) if isinstance(delivered_plan, Mapping) else None

    from .review_localization import (
        finding_detail,
        presentation_check_note,
        presentation_refusal_reason,
        untyped_finding_detail,
    )
    from .content_authority import withholding_message_key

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
            # A REMOVAL IS ITS OWN RECORD (FIT-4): the decision that removed an
            # item always reaches the doctor, never folded under another check.
            # A ROW THAT NAMES A LIBRARY ROW IS ITS OWN RECORD: folded, the row's id and name would vanish (CHALLENGE-2).
            row_ids = finding_row_ids(finding, path)
            if code in _VERIFIER_CONCERN_CODES:
                # ONE ROW PER CONCERN (audit 2026-11-23 S0): its item, the verifier's name of what it judged, its words.
                fid = finding_id(code, json.dumps(  # serialized, never joined: no field can spell another row's key
                    [path or "", str(finding.get("concern_ref") or ""), str(finding.get("cause_code") or ""), detail],
                    ensure_ascii=False))
            elif (code in _DOCTOR_ACTION_FINDINGS or code in _OWN_RECORD_FINDINGS or removes_content(code)
                    or row_ids) and path is not None:
                fid = finding_id(code, path)
            else:
                fid = finding_id(
                    "item" if path is not None else code,
                    item_key(path) if path is not None else f"{detail}|{finding.get('subject') or ''}",
                )
            # A pathless finding that states whose words its subject is
            # (`subject_source`) names its item too, e.g. a possibly missing
            # domain in the plan's language (LM-8/PL-7).
            named = (
                subjects.get(path)
                if path is not None
                else {"text": finding.get("subject"), "source": finding.get("subject_source")}
                if finding.get("subject_source")
                else None
            )
            outcome = str(finding.get("outcome") or finding.get("disposition") or "").upper()
            occurrence = str((named or {}).get("occurrence_id") or "") if path is not None else ""
            about = row_path(path) if occurrence else None
            leaf = (finding.get("delivered_paths") or {}).get(path, path)
            conflict = unresolved_conflict(code, leaf, (finding.get("verdicts") or {}).get(path)) and _on_the_plan(
                finding, path, occurrence, delivered, delivered_plan, (artifact or {}).get("delivered_paths"))
            gate = classify_finding(
                code, outcome, path, conflict=conflict,
                delivered=not (occurrence and delivered is not None and occurrence not in delivered),
            )
            language = str(finding.get("language") or "") or None
            need_gap_reason = str((finding.get("author_words_by_path") or {}).get(path) or "")
            # The presentation check's own statement about this sentence, in this reader's frame (R35).
            note = presentation_check_note(finding, path, target_language)
            row_names = finding_row_names(finding, path)
            if fid in rows:
                # A stopping grade folded under an earlier check of the same
                # item still needs the doctor's decision (fail closed).
                if gate == SAFETY_DECISION and rows[fid].gate != SAFETY_DECISION:
                    rows[fid] = rows[fid].model_copy(update={"gate": SAFETY_DECISION})
                # The same sentence refused in a second language folds into the row and the row
                # names both languages (never one language's hold shown against the other's text).
                if language and rows[fid].code == code and language not in (rows[fid].languages or []):
                    rows[fid] = rows[fid].model_copy(update={"languages": [*(rows[fid].languages or []), language]})
                if note and rows[fid].code == code and note not in rows[fid].detail:
                    rows[fid] = rows[fid].model_copy(update={"detail": f"{rows[fid].detail} {note}".strip()})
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
                claim_path=(finding.get("delivered_paths") or {}).get(path) if code in DISPLAY_ADDRESSED_CODES else path,
                message_key=withholding_message_key(finding, code),
                # Fable-API #7 F2: a finding whose kind has no typed sentence (an ASSESS concern) was stored
                # as raw English in a ru/uz/uz-Cyrl plan; it now carries the confirmed translation of the same
                # sentence, else a labelled English quote - never silent English.
                detail=" ".join(part for part in (finding_detail(
                    {**finding, "need_gap_reason": need_gap_reason, "registry_ids": row_ids,
                     "registry_names_by_language": row_names}, target_language,
                ) or untyped_finding_detail(
                    # A verifier concern is the verifier's whole sentence (S0): never cut.
                    detail if code in _VERIFIER_CONCERN_CODES else _without_paths(detail)[:500],
                    target_language, artifact), note) if part),
                subject=str((named or {}).get("text") or ""),
                # A row's identity is captured even where its words are blank;
                # whose words a subject is says nothing without the words.
                subject_source=str((named or {}).get("source") or "") if (named or {}).get("text") else "",
                # The engine's grade of the finding that named the item first
                # (the pipeline's outcome, or the policy bundle's disposition).
                outcome=outcome,
                # Its gate class and concern, assigned here at emission
                # (domain/review_gate): the one input approval, the review
                # queue and the plan writer read.
                gate=gate,
                # An unresolved conflict is its own decision, never folded with what the single Approve confirms.
                concern=f"conflict:{code}" if conflict else concern_of(code),
                row_occurrence=occurrence,
                exercise_occurrence=occurrence if about is not None and ".exercises." in about else "",
                # EXT: the need's external search receipt, a closed vocabulary.
                reason=(str(finding.get("reason") or "") if code in _RECEIPT_FINDINGS
                        else presentation_refusal_reason(finding)),
                languages=[language] if language else None,
                quoted=_quoted_words(finding, code, path),
                quoted_from_case=_quoted_from_case(finding, code, path),
                source_ids=_row_source_ids(finding, path),
                subject_names=dict((named or {}).get("names") or {}) or None,
                registry_ids=row_ids,
                registry_names_by_language=row_names or None,
                need_gap_reason=need_gap_reason,
            )
    return list(rows.values())


def finding_row_ids(finding: Mapping[str, Any], path: str | None) -> list[str] | None:
    """The library rows of this finding's row at `path`, never another path's.

    A finding over several paths states its rows per path (`registry_ids_by_path`). Its flat `registry_ids`
    then describes the finding, not a row: copied onto each path, every need served the other need's row id.
    An unbound flat list over several paths serves no id on any row: a missing id is honest, a wrong one is not."""
    by_path = finding.get("registry_ids_by_path")
    if isinstance(by_path, Mapping):
        return [str(i) for i in by_path.get(path) or ()] or None
    if len(finding.get("paths") or ()) > 1:
        return None
    return [str(i) for i in finding.get("registry_ids") or ()] or (
        [str(finding["registry_id"])] if finding.get("registry_id") else None)


def finding_row_names(finding: Mapping[str, Any], path: str | None) -> Mapping[str, Any] | None:
    """The reviewed names of the rows of this finding's row at `path`, bound as `finding_row_ids` binds the ids."""
    by_path = finding.get("registry_names_by_path")
    if isinstance(by_path, Mapping):
        return by_path.get(path)
    return None if len(finding.get("paths") or ()) > 1 else finding.get("registry_names_by_language")


def presented_plan_body(artifact: Mapping[str, Any], legacy_language: str) -> tuple[dict[str, Any], str]:
    """Project an explicitly ready view; provenance always retains the master."""
    from .plan_presentations import materialize_presentation

    master = artifact.get("clinical_master")
    views = artifact.get("plan_presentations")
    if not isinstance(master, dict) or not isinstance(views, dict):
        return artifact["plan"], legacy_language
    language = str(views["displayed_language"])
    row = views["presentations"][language]
    return materialize_presentation(master, row, expected_language=language), language


def to_generation_outcome(outcome: CandidateOutcome, target_language: str) -> GenerationOutcome:
    """The candidate's artifact as the outcome every downstream reader knows.

    A held run raises rather than returning an empty plan. The worker's failure
    path already tells a doctor that a generation stopped and why; inventing a
    plan-shaped object with nothing in it would put a blank plan on their screen
    instead.
    """
    # NEVER-FAIL: a stopped run the funnel delivered as a doctor draft
    # (application/doctor_draft.py) is a plan for the doctor, not an error.
    from .doctor_draft import is_doctor_draft

    if is_doctor_draft(outcome.artifact):
        return _draft_generation_outcome(outcome, target_language)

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
        # The finding codes explain a HOLD, a privacy stop or a model-proposed
        # disposition (their findings are the cause). A provider or infrastructure
        # failure (outcome.technical_failure) has its own code; the case's findings
        # are not its reason (staging 2026-10-17: "could not process this request
        # shape. Reasons: ACUTE_SIGNAL_PRESENT ..." named the holds as the vendor's).
        infrastructure = bool(technical and outcome.technical_failure)
        held = error_type(
            message + (" Reasons: " + " | ".join(reasons) if reasons and not infrastructure else ""),
            code=failure_code,
        )
        held.forensic_trace = {
            **candidate_safety_meta(outcome),
            "disposition": outcome.disposition,
            "failure": outcome.failure,
            "technical_failure": outcome.technical_failure,
            "findings": list(outcome.findings),
            "withheld_paths": list(outcome.withheld_paths),
        "withheld_statement_paths": list(getattr(outcome, "withheld_statement_paths", []) or []),
            "progress_phases": outcome.phases(),
            "evidence_query_audit": list(outcome.evidence_query_audit),
            "evidence_need_routing": list(outcome.evidence_need_routing),
            "safety_domain_audit": list(outcome.safety_domain_audit),
        }
        raise held

    review = dict((outcome.artifact or {}).get("safety_review") or {})
    acute_review = review.get("state") == ACUTE_ACTIVATION_REVIEW
    acute_concerns = list(review.get("concerns") or []) if acute_review else []
    presented_plan, target_language = presented_plan_body(outcome.artifact, target_language)
    plan = GeneratedPlan.model_validate(presented_plan)
    plan.output_language = target_language
    blank_sections = ensure_safety_section_findings(outcome)
    ensure_phase_length_findings(outcome)
    plan.findings = c4_findings(outcome.findings, target_language, presented_plan, artifact=outcome.artifact)
    plan.evidence_gaps = delivered_evidence_gaps(outcome.artifact, plan.findings)
    plan.case_facts = [CaseFact.model_validate(row) for row in outcome.case_facts]
    # The pipeline stops an authored abstention before an artifact exists; this
    # is the same rule at the last door, so a plan whose own verdict says it
    # must not be acted on can never be marked actionable (Codex finding 10).
    verdict = plan.verdict if hasattr(plan.verdict, "abstains") else None
    abstained_at_last_door = verdict is not None and verdict.abstains
    if abstained_at_last_door:
        # NEVER-FAIL (d12): an abstaining verdict that reached the last door is
        # delivered as what it is - a body with no phases (the entity cleared
        # them) and its reason - with the typed Doctor Attention cause. It can
        # never be marked actionable: approval refuses an abstaining result
        # until the doctor's edit gives it a plan.
        from .doctor_draft import CLINICAL_QUESTION, EVIDENCE_UNAVAILABLE
        from .review_localization import finding_detail

        cause = EVIDENCE_UNAVAILABLE if verdict.value == "evidence_unavailable" else CLINICAL_QUESTION
        plan.findings = c4_findings(
            [
                {
                    "kind": cause.lower(),
                    "outcome": "DOCTOR_ATTENTION",
                    "stage": "author",
                    "detail": finding_detail({"kind": cause}, "en") or cause,
                },
                *outcome.findings,
            ],
            target_language,
        )

    # Exercises the catalog does not hold are a NORMAL outcome, and the worker
    # counts them so the admin review queue sees what the model authored.
    authored = len(outcome.model_authored_exercises)
    accounting = outcome.physical_call_accounting or {}
    # The author identifies who wrote the plan, including when its completed
    # response was replayed. Accounting includes failed physical attempts as
    # well as successful stages; replayed stages have zero incremental cost.
    # Logical call 2 in EITHER strategy (generation_condition.AUTHORING_STAGES, Fable A2):
    # a literal three-stage name made every single_llm plan "authored" by the verifier.
    from .generation_condition import AUTHORING_STAGES

    author_calls = [call for call in outcome.calls if call.operation in AUTHORING_STAGES]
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
        # E2-10: keyed to the review STATE, as the reasons below are. A
        # current-acute status whose only finding was dismissed leaves
        # `concerns` empty, and the level stayed "routine" with no push.
        escalation_level="escalated"
        if (blank_sections or acute_review or abstained_at_last_door)
        else "routine",
        escalation_reasons=(
            ([{"code": SAFETY_SECTION_FINDING, "count": len(blank_sections)}] if blank_sections else [])
            + (
                [{"code": "acute_activation_review", "count": len(acute_concerns) or 1}]
                if acute_review
                else []
            )
            + ([{"code": "generation_draft_awaiting_doctor", "count": 1}] if abstained_at_last_door else [])
        ),
    )


def _draft_generation_outcome(outcome: CandidateOutcome, target_language: str) -> GenerationOutcome:
    """A doctor draft (application/doctor_draft.py) in the shape the worker persists.

    The body is the plan contract's fail-closed shape: an abstaining verdict,
    no phases, the typed reason. It is escalated so the doctor's screen raises
    it now, and it is never actionable: approval refuses it until the doctor
    has written the plan. Accounting is the run's own, as for any plan.
    """
    from .doctor_draft import ACUTE_UNDER_PRIVACY, DRAFT_ESCALATION_CODE, PRIVACY_WITHHELD

    artifact = outcome.artifact or {}
    presented_plan, target_language = presented_plan_body(artifact, target_language)
    plan = GeneratedPlan.model_validate(presented_plan)
    plan.output_language = target_language
    plan.findings = c4_findings(list(artifact.get("draft_findings") or []), target_language)
    plan.case_facts = [CaseFact.model_validate(row) for row in artifact.get("draft_case_facts") or []]
    review = dict(artifact.get("safety_review") or {})
    acute_review = review.get("state") == ACUTE_ACTIVATION_REVIEW
    accounting = outcome.physical_call_accounting or {}
    model_call = next((call for call in reversed(outcome.calls) if call.model), None)
    draft = dict(artifact.get("draft") or {})
    meta = candidate_safety_meta(outcome)
    if draft.get("cause") in {PRIVACY_WITHHELD, ACUTE_UNDER_PRIVACY}:
        # A privacy stop projects no case-derived text anywhere, the safety
        # block included (its five case-text keys; plan_writer drops them from
        # the plain row, and here they are not written at all).
        for key in (
            "disclosure_provenance",
            "disclosed_absences",
            "evidence_query_audit",
            "evidence_need_routing",
            "safety_domain_audit",
            "registry_names_rebound",
        ):
            meta[key] = []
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
        ai_suggested_exercise_count=0,
        safety_meta={
            **meta,
            # PHI-free: the typed cause, the layer and the kinds, never text.
            "doctor_draft": {
                "cause": draft.get("cause"),
                "stage": draft.get("stage"),
                "disposition": draft.get("disposition"),
                "failure": draft.get("failure"),
                "technical_code": draft.get("technical_code"),
                "held_for": draft.get("held_for"),
                "outcome": draft.get("outcome"),
            },
            "clinical_gap_disclosures": [],
        },
        artifact=artifact,
        llm_model=model_call.model if model_call else "",
        llm_provider=model_call.provider if model_call else "",
        verdict=str(plan.verdict.value if hasattr(plan.verdict, "value") else plan.verdict),
        is_actionable=False,
        requires_doctor_review=True,
        escalation_level="escalated",
        escalation_reasons=[{"code": DRAFT_ESCALATION_CODE, "count": 1}]
        + ([{"code": "acute_activation_review", "count": 1}] if acute_review else []),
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
            "safety_domain_audit": list(outcome.safety_domain_audit),
            "clinical_hold_details": [detail.as_dict() for detail in outcome.clinical_hold_details],
            # PHI-free provenance of the hold itself.
            **candidate_safety_meta(outcome),
            "disposition": outcome.disposition,
            "failure": outcome.failure,
            "findings": list(outcome.findings),
            "withheld_paths": list(outcome.withheld_paths),
        "withheld_statement_paths": list(getattr(outcome, "withheld_statement_paths", []) or []),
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
        # What the check asked for. The verifier's English, quoted in the reader's language (SR-13): this path was
        # the only one a hold reaches, and it kept the subject alone.
        if str(issue.get("requested_clarification") or "").strip():
            from .review_localization import untyped_finding_detail

            row["verifier_request"] = untyped_finding_detail(
                str(issue["requested_clarification"]).strip(), presentation.get("output_language"), None)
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
        "withheld_statement_paths": list(getattr(outcome, "withheld_statement_paths", []) or []),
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
        codes = finding_reason_codes(finding)
        key = f"{kind}:{'+'.join(codes)}" if codes else kind
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


# THE FIVE NAMES A FINDING GIVES ITS MACHINE REASON, in precedence order. Producers chose them locally:
# `code` (source quotations), `cause_code` (the presentation operation's typed refusal), `reason`
# (dose gaps, registry gaps, source gaps), `reason_codes` (medicine proposals), `problems` (registry-gap
# review codes as a list; refused presentation texts as a path -> problem map, read by value). Reading only `code` lost the
# cause of every unproduced presentation (preview jobs 0e0441f9/95f65f8f, engine 8e3ea20: the record said
# generation_presentations_not_completed and nowhere PRESENTATION_REFRESH_SOURCE_EXCEEDS_BOUND) and whether a
# dose gap was a cadence or an amount. tests/unit/test_every_finding_reason_reaches_the_record.py holds every
# finding literal to these names.
FINDING_REASON_KEYS: tuple[str, ...] = ("code", "cause_code", "reason", "reason_codes", "problems")
REASON_NOT_AN_IDENTIFIER = "REASON_NOT_AN_IDENTIFIER"
_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,79}")


def finding_reason_codes(finding: Mapping[str, Any]) -> tuple[str, ...]:
    """The machine reason of a finding under the first of FINDING_REASON_KEYS it states.

    The reviewed producers supply machine identifiers. This syntax check is not
    a privacy classifier: their producer contracts own that distinction. A value
    outside the identifier grammar is named REASON_NOT_AN_IDENTIFIER instead of
    being copied into the key."""
    for key in FINDING_REASON_KEYS:
        raw = finding.get(key)
        values = list(raw.values()) if isinstance(raw, Mapping) else raw if isinstance(raw, (list, tuple)) else [raw]
        stated = [str(value).strip() for value in values if value not in (None, "") and str(value).strip()]
        if stated:
            return tuple(sorted({value if _IDENTIFIER.fullmatch(value) else REASON_NOT_AN_IDENTIFIER
                                 for value in stated}))
    return ()


def candidate_safety_meta(outcome: CandidateOutcome) -> dict[str, Any]:
    """What the doctor and the operator need to know about how this was made.

    NOT PHI-free (ledger C1-10). Most keys are counts, paths, states, codes and
    the policy identity, but five carry text derived from the case or authored
    about it: `disclosure_provenance` (assessment conflicts and missing facts,
    quoted), `disclosed_absences`, `evidence_query_audit` and
    `evidence_need_routing` and `safety_domain_audit` (search requests and
    relevance reasons built from the case) and
    `registry_names_rebound[].was` (author text). The job stores this block
    encrypted; the plain plan row drops those keys
    (plan_writer.SAFETY_META_CASE_TEXT_KEYS).
    """
    # EVERY ROW THAT SENDS NCBI REQUESTS (U31). The retraction refresh is an ESummary request of its
    # own; reading the search dispatches alone reported 47 of 50 requests and 0 of 2 429s as complete.
    dispatches = [row for row in outcome.evidence_query_audit
                  if row.get("kind") in {"pubmed_dispatch", "pubmed_retraction_refresh"}]
    # A search fans out into ESearch/ESummary/EFetch and transient retries.
    # Stable attempt ids avoid double counting a checkpoint shared by queries.
    ncbi_attempts = {
        attempt["request_id"]: attempt
        for row in dispatches
        for attempt in row.get("http_requests", [])
        if isinstance(attempt, dict) and attempt.get("request_id")
    }
    # openFDA: one row can hold an exact request, a salt-form request and 429 retries. A per-row flag
    # counted 8 of 11 requests (U31). Stable receipt ids avoid double counting a memo hit.
    openfda_attempts = {
        attempt["request_id"]: attempt
        for row in outcome.evidence_query_audit if row.get("kind") == "drug_label_lookup"
        for attempt in row.get("http_requests", [])
        if isinstance(attempt, dict) and attempt.get("request_id")
    }
    from app.core.database_metrics import current_metrics

    measured = current_metrics()
    return {
        "pipeline": "three-layer",
        # S1: per-locale localization timing, and this run's database
        # acquisition (pool wait included) and query time so far. None outside
        # a measured worker run: absent, not zero.
        "localization_timeline": list(getattr(outcome, "localization_timeline", None) or []),
        "database_metrics": measured.snapshot() if measured is not None else None,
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
        # Required questions the search budget or window left unasked (query ids; F5b).
        "evidence_unasked": list(getattr(outcome, "evidence_unasked", None) or []),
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
            "safety_domain_audit": list(getattr(outcome, "safety_domain_audit", None) or []),
        "evidence_ncbi_http_requests": len(ncbi_attempts),
        "evidence_ncbi_http_retries": sum(attempt.get("attempt", 1) > 1 for attempt in ncbi_attempts.values()),
        "evidence_ncbi_http_429s": sum(attempt.get("http_status") == 429 for attempt in ncbi_attempts.values()),
        "evidence_ncbi_http_accounting_complete": all("http_requests" in row for row in dispatches),
        "evidence_ncbi_http_accounting_scope": "recorded_retrieval_audit_including_checkpoints",
        "evidence_openfda_http_requests": len(openfda_attempts),
        "evidence_openfda_http_429s": sum(a.get("http_status") == 429 for a in openfda_attempts.values()),
        "registry_offered": outcome.registry_offered,
        # THE REQUEST AND THE ANSWER behind every exercise in the plan: what
        # layer 1 asked the catalogue for, and which rows it offered. Closed
        # vocabulary, clinical concept words and registry ids; no case text.
        "registry_targeting": dict(outcome.registry_targeting),
        "registry_pool_ids": list(outcome.registry_pool_ids)[:80],
        "privacy_quarantined": list(outcome.privacy_quarantined),
        # Reason per withheld path (admission:<rule> or verdict:<kind>[codes]).
        # Paths and codes only, never case text. In path order, never insertion order: producers record reasons
        # while iterating sets, so the stored order - and past the bound, the stored subset - followed the
        # process's hash seed (RC-25).
        "withheld_reasons": dict(sorted(outcome.withheld_reasons.items())[:200]),
        # An exercise the catalog did not hold is authored and kept; naming them
        # is how the catalog learns what it is missing.
        "model_authored_exercises": list(outcome.model_authored_exercises),
        "withheld_paths": list(outcome.withheld_paths),
        "withheld_statement_paths": list(getattr(outcome, "withheld_statement_paths", []) or []),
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
        "source_occurrence_review_required": ({
            "code": "SOURCE_OCCURRENCE_REVIEW_REQUIRED",
            "action": "review_sources_before_new_submission",
            "details": list(outcome.source_occurrence_review_required),
        } if outcome.source_occurrence_review_required else None),
        "media_bindings": list(outcome.media_bindings),
        "artifact_signature": (outcome.artifact or {}).get("artifact_signature"),
        "policy_version": outcome.policy_version or (outcome.artifact or {}).get("policy_version"),
        "policy_hash": outcome.policy_hash or (outcome.artifact or {}).get("policy_hash"),
        "progress_phases": (outcome.artifact or {}).get("progress_phases"),
        # NEED-1: fact ids, need ids and states only (application/need_closure).
        "need_closure": dict(getattr(outcome, "need_closure", None) or {}),
        # PH: needs grounded in current function, with their first phase and day.
        "current_function_schedule": list(getattr(outcome, "current_function_schedule", None) or []),
        # CON: case-wide restrictions and the binding alert that carries each.
        "case_restrictions": list(getattr(outcome, "case_restrictions", None) or []),
        # FABLE 7 #1: active acute findings and the delivered alert that carries each.
        "acute_findings_record": dict(getattr(outcome, "acute_findings_record", None) or {}),
    }
