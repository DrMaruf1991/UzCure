"""ASSESS → AUTHOR → VERIFY: the whole generation in three logical model calls.

WHAT THIS REPLACES. The incumbent spends eleven provider calls on its cheapest
possible case and 19.1 on a measured production average, across sixteen stages
that interpret the case twice, plan and translate queries in separate calls,
author the clinical content twice — once as a claim graph and again as a plan —
and then correct it on 88% of jobs. This module is the same work in three:

    LAYER 1 ASSESS   one reading of the case that yields the facts, the
                     data-quality findings, the privacy classification, the
                     acute findings, rehabilitation readiness AND the evidence
                     questions.
    LAYER 2 AUTHOR   one writing of the complete candidate, as consequential
                     statements that each carry their own origin.
    LAYER 3 VERIFY   one independent adjudication of the complete artifact, in
                     as many physical batches as the claim count requires — and
                     INSIDE THE SAME LAYER, at most one bounded repair of the
                     claims it rejected as repairable, followed by deterministic
                     re-validation and re-adjudication of only what changed.

There is no fourth layer. Repair is not one: it is layer 3 acting on its own
rejections, from the facts and evidence it already holds, once.

WHAT STAYS OUT OF THE MODEL. Only the technical controls a model must never
hold: who may generate for this patient, which tenant the data belongs to,
whether a field may be sent to this provider, whether an id was actually
supplied by the server, whether a HOLD stands, what the database state becomes,
and what is finally bound and delivered. Everything clinical — what the case
means, what literature it needs, what the plan should say, whether a claim is
supported — is the model's, because encoding it here would mean writing
clinical policy as Python branches that no clinician signed.

WHAT A REGISTRY MISS MEANS. The internal exercise catalog is a FAST PATH and a
subset, never the source of truth. An exercise the model proposes that the
catalog does not hold is a NORMAL outcome: it is kept, marked as model-authored
rather than registry-backed, verified like any other authored claim, and queued
for catalog review. Only a claim that CITES a registry id the registry does not
have is refused, because that is an invented citation rather than a gap.

THE ONLY PIPELINE. The worker runs this for every generation (A-CALL-3).
"""

from __future__ import annotations

from .disclosure_localization import (
    disclosures_for_delivery,
    conflict_disclosure_sources,
    disclosure_claims,
    required_disclosures,
)
from .safety_review_localization import localized_safety_review, safety_review_disclosures

import asyncio
import logging
import json
import math
import re

from pydantic import ValidationError as PydanticValidationError

from app.features.plan_generation.domain.entities import GeneratedPlan
from app.features.plan_generation.application.fact_authority import (
    SOURCE_MEMBERSHIP_ONLY, doctor_source_facts, provider_source_facts,
)
from app.features.plan_generation.application.source_coverage import source_coverage_findings
from app.features.plan_generation.domain.finding_subjects import (
    case_fact_subject,
    SUBJECT_MAX_CHARS,
    subjects_for,
)
import time
from dataclasses import replace as dataclasses_replace
from typing import Any, Iterable, Mapping, Sequence

from app.features.plan_generation.application.candidate_budget import (
    CaseSignal,
    budget_for,
    hold_rather_than_spend,
    opening_signal,
    blocking_missing_facts,
    disclosed_missing_facts,
    normalise_data_quality,
)
from app.features.plan_generation.application.function_router import (
    RoutingDecision,
    assess_structured_data,
    needs_repair,
    route,
)
from app.features.plan_generation.application.technical_failure import technical_failure_summary
from app.features.plan_generation.application.assessment_source_contract import assessment_schema
from app.features.plan_generation.application.registry_naming import registry_display_name
from app.features.plan_generation.application.registry_gap import (
    FINDING_KIND as REGISTRY_GAP_FINDING_KIND,
    registry_gap_review,
)
from app.features.plan_generation.application.plan_value_contract import (
    body_source_violations,
    replacement_plan,
)
from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
from app.features.plan_generation.application.dispatch_budget import (
    MIN_PROVIDER_CALL_SECONDS,
    PRESENTATION_STAGES,
    CandidateJobBudgetBoundary,
    bind_to_generation_deadline,
    generation_seconds_remaining,
    physical_calls_available,
)
from app.features.plan_generation.application.llm_functions import (
    ARTIFACT_VERIFICATION_SCHEMA,
    AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
    ASSESS_PATIENT_CONTEXT_PROMPT,
    CONTRACT_VERSION,
    GROUNDED_REHAB_PLAN_SCHEMA,
    DELIVERED_PLAN_SCHEMA,
    SERVER_PLAN_ACTIONS,
    current_author_answer,
    validate_assessed_fact_source_quotes,
    LayerOperation,
    LLMFunction,
)
from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    LLMRequest,
    RegistryExercise,
)
from app.features.plan_generation.application.safety_review import (
    build_safety_review,
    is_clinical_hold,
)
from app.features.plan_generation.application.clinical_hold import (
    project_clinical_hold_details,
)
from app.core.phi_deid import deidentify
# run() holds every stage inside patient_identity_scope, so the outbound-query egress
# guard sees the patient's record names for the whole run (audit R7).
from app.core.outbound_query_guard import patient_identity_scope
from app.features.plan_generation.policy import failure_policy as fp
from app.features.plan_generation.policy.bundle import VersionedPolicyBundle
from app.features.plan_generation.policy import engine as policy_engine

# The parts moved to `pipeline/`. Names this module's code calls are imported plainly
# and looked up here at call time (so a test that patches `candidate_pipeline.X`
# still reaches `_run`); names only other modules import from here are explicit
# re-exports (`X as X`).
from app.features.plan_generation.application.pipeline.outcome import (
    CandidateOutcome,
    LayerCallFailed,
    StageCall,
    _account_abandoned_call,
    _stricter,
    attribute_aborted_seconds,
    optional_call_may_be_abandoned,
    routing_summary,
)
from app.features.plan_generation.application.pipeline.assessment import (
    ABSTAINING_PLAN_VERDICTS,
    DISPATCHED_FIELDS,
    EVIDENCE_GAP_FINDINGS,
    REQUIRED_EVIDENCE_COVERAGE_GAP,
    REQUIRED_EVIDENCE_NOT_SEARCHED,
    REQUIRED_EVIDENCE_DEADLINE_REACHED,
    UNLINKED_EVIDENCE_GAP,
    SOURCE_PREPARATION_FAILED,
    UNRESOLVED_INTAKE_COVERAGE,
    _SOURCE_PREPARATION_REASONS,
    _source_preparation_context,
    align_assessment_quotes,
    assign_fact_ids as assign_fact_ids,
    cap_evidence_queries,
    ids_referenced_by_assessment,
    retrieval_group_key,
    with_fact_ids,
)
from app.features.plan_generation.application.pipeline.verify_support import (
    MAX_VERIFY_BATCH as MAX_VERIFY_BATCH,
    _EXERCISE_PATH as _EXERCISE_PATH,
    _REPAIR_ALTERNATES as _REPAIR_ALTERNATES,
    _paths_reason as _paths_reason,
    is_safety_leaf,
    plan_leaf,
    repaired_exercise_unbound,
    safety_query_ids as safety_query_ids,
    safety_replacement_narrows,
)
from app.features.plan_generation.application.pipeline.plan_metadata import (
    TIMELINE_CLAIM_PATH,
    derive_timeline,
    timeline_inputs,
    timeline_paths,
)
from app.features.plan_generation.application.pipeline.registry_binding import (
    EXERCISE_DRAFT_WITHHELD_FIELDS as EXERCISE_DRAFT_WITHHELD_FIELDS,
    RegistryTranslationUnavailable,
    bind_media,
    native_media_requests,
    draft_exercise,
    draftable_exercise_refusals,
    name_registry_exercises,
    touches_exercises,
    registry_binding_problems,
    registry_support_statements,
    unrecorded_safety_findings,
)
from app.features.plan_generation.application.pipeline.claim_paths import (
    PLAN_FIELD_SEMANTICS as PLAN_FIELD_SEMANTICS,
    _provenance_only as _provenance_only,
    canonical_claim_path,
    canonicalise_claim_paths,
    materialize_author_statement_references,
    claim_neighbourhood,
    consequential_plan_leaves,
    recheck_scope,
    unverified_plan_content,
    verification_claim_reference as verification_claim_reference,
    verification_review_items,
    with_plan_leaf_claims,
)
from app.features.plan_generation.application.pipeline.plan_body import (
    DOCTOR_COMPLETABLE_SECTIONS,
    EXERCISE_DOSE_FINDING as EXERCISE_DOSE_FINDING,
    NON_EMPTY_PLAN_SECTIONS as NON_EMPTY_PLAN_SECTIONS,
    REQUIRED_PLAN_SCALARS as REQUIRED_PLAN_SCALARS,
    UNSIGNED_ARTIFACT_FIELDS as UNSIGNED_ARTIFACT_FIELDS,
    _phase_length_days as _phase_length_days,
    artifact_signature,
    signature_matches as signature_matches,
    prune_plan,
    repair_plan_homoglyphs,
    signable_payload as signable_payload,
    undisclosed_empty_sections,
    undosed_exercise_paths as undosed_exercise_paths,
    drop_cadence_labels,
    dose_awaiting_findings,
    CADENCE_LABEL_GATE,
    validate_plan_body,
)
from app.features.plan_generation.application.pipeline.admission import AdmissionMixin
from app.features.plan_generation.application.pipeline.registry_orchestration import (
    AUTHORED_EXERCISE_UNCITED_WITHHELD,
    REASON_AUTHORED_UNCITED,
    REASON_REFINEMENT_BLOCKED,
    REASON_NEED_MISMATCH,
    REGISTRY_EXERCISE_NEED_MISMATCH_WITHHELD,
    REGISTRY_EXERCISE_NEED_UNBOUND_WITHHELD,
    REGISTRY_GAP_EXERCISE_WITHHELD,
    REGISTRY_NEED_DECISION_INVALID,
    GAP_REASON_NOT_PLANNED,
    retrieval_condition_findings,
    retrieval_identity_findings,
    assessment_fields_absent_findings,
    retrieval_needs_absent_findings,
    retrieval_needs_not_searched_findings,
    care_needs,
    conditional_exercise_questions,
    conditional_gap_reasons,
    retrieval_needs,
    SERVER_WITHHELD_EXERCISE_REASONS,
    author_schema_for_needs,
    exercises_of,
    need_binding_violations,
    need_mismatch_paths,
    other_condition_exercise_findings,
    library_rows_found_for_gaps,
    REGISTRY_DECISION_NOT_DELIVERED,
    undelivered_registry_decisions,
    undelivered_registry_decision_findings,
    library_rows_found_findings,
    REASON_GAP_ROWS_FOUND,
    registry_condition_keys,
    uncited_authored_exercises,
    validate_need_decisions,
)
from app.features.plan_generation.application.pipeline.sources import SourcesMixin
from app.features.plan_generation.application.pipeline.verification import VerificationMixin


logger = logging.getLogger(__name__)


# Layer 3 (`VerificationMixin`), deterministic admission (`AdmissionMixin`) and
# retrieval, registry rows, records and stops (`SourcesMixin`) live in `pipeline/`.



# The one scheduling field with no neutral value (a required integer): when the
# verifier refuses it, the authored cap is delivered unverified for the doctor
# (C.6-1), never pruned into an invalid plan.
from app.features.plan_generation.application.pipeline.plan_body import (  # noqa: E402
    DELIVERED_UNVERIFIED_LEAVES as _CAP_DELIVERED_UNVERIFIED,
)

def _context_overflow(exc: BaseException | None) -> dict[str, Any] | None:
    """The measurement a context overflow carried, from the failure's cause chain.

    Numbers and the stage only (OM-81): the doctor is told which part did not
    fit and by how much, never shown a request.
    """
    from app.features.plan_generation.domain.errors import ContextOverflowError

    seen: set[int] = set()
    while exc is not None and id(exc) not in seen and len(seen) < 8:
        seen.add(id(exc))
        if isinstance(exc, ContextOverflowError):
            return {
                "stage": str(exc.stage or ""),
                "input_tokens": int(exc.input_tokens or 0),
                "limit_tokens": int(exc.limit_tokens or 0),
                "output_ceiling": int(exc.output_ceiling or 0),
            }
        exc = exc.__cause__ or exc.__context__
    return None


def _static_first(payload: Mapping[str, Any], static_keys: Sequence[str]) -> str:
    """The user message with the keys that are the same across cases FIRST.

    A provider prefix cache reuses only a byte-identical prefix. With
    sort_keys the per-case `case` text came before the registry vocabulary
    (16 KB, the same for every job), so that vocabulary was never cacheable
    (ledger live-A A6). The static keys lead in the given order; the rest
    follow, sorted, exactly as before. Inner objects stay canonically sorted.
    """
    head = [key for key in static_keys if key in payload]
    tail = sorted(key for key in payload if key not in head)
    parts = [
        json.dumps(key, ensure_ascii=False) + ": " + json.dumps(payload[key], ensure_ascii=False, sort_keys=True)
        for key in head + tail
    ]
    return "{" + ", ".join(parts) + "}"


def _contract_checked(response: Any, wire_schema: Mapping[str, Any]) -> bool:
    """Whether the server already validated this answer against exactly the schema it was sent."""
    digest = str(getattr(response, "contract_checked", "") or "")
    return bool(digest) and digest == fp.schema_digest(wire_schema)


class _RunState:
    """One generation's working values, handed from each stage of `CandidatePipeline._run` to the next.

    A stage reads the values earlier stages produced into locals of the same name and records, at its
    end, the ones a later stage reads. Nothing else is shared: a stage's own intermediate values stay
    in that stage. Mutable values (the outcome, the plan, lists of findings) are the same objects
    throughout, exactly as they were as locals of one function.
    """

    def __init__(self, **values: Any) -> None:
        self.__dict__.update(values)



def _source_refusal_in(exc: BaseException | None, *, limit: int = 8) -> BaseException | None:
    """The source grant refusal (SourceUseRefused) in a bounded cause chain, if any."""
    from .evidence_gaps import is_source_refusal

    seen: set[int] = set()
    while exc is not None and len(seen) < limit and id(exc) not in seen:
        seen.add(id(exc))
        if is_source_refusal(exc):
            return exc
        exc = exc.__cause__ or exc.__context__
    return None


async def _answered_from_checkpoint(llm: Any, request: Any) -> bool:
    """Whether `llm` answers `request` from a completed checkpoint entry, sending nothing."""
    probe = getattr(llm, "answers_from_checkpoint", None)
    if probe is None:
        return False
    try:
        return bool(await probe(request))
    except Exception:  # noqa: BLE001 - an unreadable checkpoint is a dispatch, bound as one
        return False



_CITATION_IDS = ("pmid", "evidence_id", "registry_id", "patient_fact_id", "clinician_fact_id")


def _invented_citations(statements: Sequence[Any], kept: Sequence[Any],
                        withheld: Sequence[tuple[str, str]]) -> list[str]:
    """Paths of withheld statements that cited an id admission refused.

    Admission withholds in statement order, so the n-th withheld reason belongs
    to the n-th statement not kept. A statement the author withheld itself, or
    one that names no id, cites nothing invented.
    """
    reasons = iter(withheld)
    invented = []
    for statement in statements:
        if not isinstance(statement, dict) or any(statement is row for row in kept):
            continue
        path, reason = next(reasons, ("", ""))
        provenance = statement.get("provenance") or {}
        if reason != "AUTHOR_WITHHELD" and any(str(provenance.get(key) or "").strip() for key in _CITATION_IDS):
            invented.append(path)
    return invented

class CandidatePipeline(VerificationMixin, AdmissionMixin, SourcesMixin):
    """Three model calls, with the deterministic kernel around them."""

    async def _call(self, request: LLMRequest) -> Any:
        """Every provider call in this pipeline goes through here.

        A timeout, a transport error and a reply with no structured output are
        three different facts, and each one is a named failure. None of them is
        a reason to continue: a layer that did not answer has not agreed.
        """
        # A CALL THAT FAILED WAS STILL A CALL. It was billed, it took time and
        # it belongs in the count; a run that died on its first provider call
        # used to report zero physical calls (Codex re-audit, 2026-09-05). The
        # failure carries the call's record and `run()` appends it.
        # Compact before checkpointing and recording so replay names the exact
        # first request. Only JSON serialization whitespace changes: all clinical
        # strings, values, array order and the shared Verify prefix stay intact.
        from .candidate_recovery import lossless_request

        request = lossless_request(request)
        stage = str(request.generation_stage or "")
        began = time.monotonic()
        if (
            self._generation_deadline is not None
            and getattr(request, "generation_deadline_monotonic", None) is None
        ):
            request = dataclasses_replace(
                request, generation_deadline_monotonic=self._generation_deadline
            )

        def failed_call(response: Any = None) -> StageCall:
            call = self._record(stage, 0, response)
            call.latency_ms = call.latency_ms or int((time.monotonic() - began) * 1000)
            return call

        try:
            # THE CALL GETS WHAT REMAINS OF THE ONE GENERATION DEADLINE, never
            # its stage's own constant (dispatch_budget.GENERATION_DEADLINE_SECONDS).
            #
            # THE DEADLINE GATES DISPATCH, NEVER A REPLAY. A call whose answer the
            # job's checkpoint already holds costs no provider second and no
            # spend; refusing it for want of its stage's reserve threw away paid
            # work and ended the attempt before the stage that held the job
            # (staging job 05d9d0e9, attempt 3: the Assess replay refused with
            # 153 s left, so the draft blamed a processing limit). The dispatch
            # path binds every physical attempt itself (CandidateRecoveryProvider).
            if not await _answered_from_checkpoint(self._llm, request):
                request = bind_to_generation_deadline(request)
            response = await self._llm.call_with_tool(request)
        except (TimeoutError, asyncio.TimeoutError) as exc:
            failed = LayerCallFailed(
                fp.decide(
                    fp.FailureKind.LLM_TIMEOUT,
                    f"{request.generation_stage}: the call exceeded its deadline ({exc})",
                )
            )
            failed.failed_call = failed_call()
            raise failed from exc
        except Exception as exc:  # noqa: BLE001 — every provider error is typed here
            classified = technical_failure_summary(exc)
            technical_kind = {
                "CANDIDATE_JOB_BUDGET_BOUNDARY": fp.FailureKind.JOB_BUDGET_BOUNDARY,
                "GENERATION_DEADLINE_REACHED": fp.FailureKind.LLM_TIMEOUT,
                "CANDIDATE_DISPATCH_UNRESOLVED": fp.FailureKind.DISPATCH_UNRESOLVED,
                "CANDIDATE_RECOVERY_EXHAUSTED": fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
                "PHYSICAL_CALL_CAP_REACHED": fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
                "GENERATION_SPEND_CAP_REACHED": fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
                "CONTRACT_CHANGED": fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
                "DATABASE_UNAVAILABLE": fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
                "CONTEXT_OVERFLOW": fp.FailureKind.CONTEXT_CAPACITY,
                "LLM_TRUNCATED": fp.FailureKind.OUTPUT_TRUNCATED,
                "LLM_DEGENERATE_OUTPUT": fp.FailureKind.DEGENERATE_OUTPUT,
                "LLM_POSTPROCESSING_ERROR": fp.FailureKind.LOCAL_RUNTIME_FAILURE,
                "LLM_RUNTIME_DEPENDENCY_MISSING": fp.FailureKind.LOCAL_RUNTIME_FAILURE,
                # Refused before the network: no answer exists to be malformed.
                "UNLEDGERED_DISPATCH": fp.FailureKind.LOCAL_RUNTIME_FAILURE,
                "LOGICAL_CALL_CONTRACT_REFUSED": fp.FailureKind.LOCAL_RUNTIME_FAILURE,
                # The model returned no structured answer: that IS the
                # malformed-response case, and only it maps to INVALID_JSON.
                "TOOL_CALL_MISSING": fp.FailureKind.INVALID_JSON,
                "LLM_TIMEOUT": fp.FailureKind.LLM_TIMEOUT,
                "EVIDENCE_SOURCE_UNREACHABLE": fp.FailureKind.EVIDENCE_SOURCE_UNREACHABLE,
                # Anything else is named for what is known about it -- nothing
                # -- and promised no retry (ledger C1-8: it defaulted to the
                # retryable INVALID_JSON).
            }.get(classified["code"], fp.FailureKind.UNCLASSIFIED_TECHNICAL_FAILURE)
            if classified["code"].startswith("PROVIDER_"):
                technical_kind = fp.FailureKind.PROVIDER_UNAVAILABLE
            failed = LayerCallFailed(
                fp.decide(
                    technical_kind,
                    f"{request.generation_stage}: {type(exc).__name__}",
                )
            )
            if getattr(exc, "physical_call", True):
                failed.failed_call = failed_call()
            raise failed from exc
        if not isinstance(getattr(response, "tool_input", None), dict):
            failed = LayerCallFailed(
                fp.decide(
                    fp.FailureKind.INVALID_JSON,
                    f"{request.generation_stage}: no structured output was returned",
                )
            )
            failed.failed_call = failed_call(response)
            raise failed
        return response

    @staticmethod
    def _log_effort_cap(stage: str, budget: Budget) -> Budget:
        """A bounded effort is said, not silent: the ledger shows the served effort
        and this line names the requested one and the deadline (G1, 2026-10-17)."""
        for driver in budget.drivers:
            if driver.startswith("effort_capped_by_deadline") or driver.startswith("effort_unfunded_by_deadline"):
                logger.warning("plan_v2_effort_bounded stage=%s %s deadline_s=%s", stage, driver, budget.deadline_s)
        return budget

    def __init__(
        self,
        *,
        llm: Any,
        evidence_retriever: Any,
        exercise_repo: Any,
        policy: VersionedPolicyBundle,
        provider_name: str = "openai",
        registry_pool_limit: int = 40,
        retrieval_top_k: int = 5,
        evidence_deadline_s: float = 60.0,
        max_evidence_queries: int = 8,
        generation_deadline_monotonic: float | None = None,
        author_model_fixed: bool = False,
        media_admission: Any = None,
        effort_seconds_by_stage: Mapping[str, Mapping[str, float]] | None = None,
        effort_headroom: float = 1.25,
    ) -> None:
        self._llm = llm
        # Measured whole-call seconds per effort for the vendor's pinned models
        # (anthropic_provider.effort_seconds_by_stage); the budget bounds the
        # author's effort by its deadline with it. Empty: no bound (OpenAI).
        self._effort_seconds_by_stage: dict[str, Mapping[str, float]] = dict(effort_seconds_by_stage or {})
        self._effort_headroom = float(effort_headroom)
        # The server's native-media admission for the final binding stage
        # (infrastructure/native_plan_media.py in the worker). None: no
        # demonstration is admitted, and every reviewed registry video is
        # stated unavailable with its reason; the plan itself is unaffected.
        self._media_admission = media_admission
        # The provider authors with one pinned model whatever the routing tier
        # (LM-4); the budget then uses effort, not tier, as the complexity lever.
        self._author_model_fixed = bool(author_model_fixed)
        # The one product deadline every provider call is cut to (None: unbounded,
        # a bench or replay run).
        self._generation_deadline = generation_deadline_monotonic
        self._evidence = evidence_retriever
        self._exercises = exercise_repo
        self._policy = policy
        from app.features.plan_generation.policy.execution_contract import ExecutionContract
        self._execution = ExecutionContract.from_bundle(policy)
        self._provider = provider_name
        self._pool_limit = registry_pool_limit
        # Candidates per retrieval need (PLAN_GENERATION_RETRIEVAL_TOP_K).
        self._retrieval_top_k = int(retrieval_top_k)
        # The language the case was requested in; the stage budget reads it (candidate 43).
        self._budget_language: str | None = None
        self._evidence_deadline_s = float(evidence_deadline_s)
        self._max_evidence_queries = int(max_evidence_queries)

    # ── the run ───────────────────────────────────────────────────────────

    @staticmethod
    def _derived_presentations(outcome: Any, master: dict, requested_language: str) -> dict:
        """THE FOUR PRESENTATIONS ARE DERIVED, NOT BOUGHT (owner, 2026-10-09: exactly three paid calls).

        The author wrote each English text with its three translations; the verifier, in its one call,
        judged each translation's clinical equivalence; registry texts carry their reviewed locales. No
        translation or check request is made here."""
        from .plan_presentations import derive_presentations, valid_final_presentation_body

        presenting = time.monotonic()
        views = derive_presentations(
            master=master, requested=requested_language,
            pairs=outcome.presentation_texts, fidelity=outcome.presentation_fidelity,
            numeric_evidence=outcome.presentation_numeric_evidence,
            validate_body=valid_final_presentation_body,
        )
        # THE AUTHOR ANSWER'S COVERAGE IS STATED (root L1): staging stored only per-locale
        # "translation_missing", never that the one AUTHOR answer had left 100% of the plan's texts
        # untranslated.
        from .plan_presentations import (
            PRESENTATION_FIDELITY_UNJUDGED, derive_review_presentations, presentation_coverage,
            presentation_text_findings, review_requirement_texts,
        )

        views["author_coverage"] = presentation_coverage(master, outcome.presentation_texts)
        # The doctor-facing review (safety review, disclosures) in each language, judged in the same calls (A-04).
        views["review"] = derive_review_presentations(
            outcome.disclosure_provenance, outcome.presentation_texts, outcome.presentation_fidelity,
            outcome.presentation_numeric_evidence, declared=(master.get("plan") or {}).get("untranslated_terms") or (),
            requirements=review_requirement_texts([*(outcome.artifact.get("statements") or []),
                                                   *(outcome.artifact.get("doctor_review_proposals") or {}).values()]))
        # Every sentence a language could not present is named to the doctor (Fable audit 5, F1).
        outcome.findings.extend(presentation_text_findings(
            views, outcome.presentation_issues, plan=master.get("plan")))
        # THE VERIFIER JUDGED NOTHING IS A FACT OF ITS OWN (F3, en job 00a30058):
        # texts it returned no judgement for stay unverified (fail closed) and
        # the doctor is told the check did not run for them, not that they
        # were found inequivalent.
        if outcome.presentation_fidelity_unjudged:
            total = len(outcome.presentation_texts or {}) or len(outcome.presentation_fidelity)
            outcome.findings.append({
                "kind": PRESENTATION_FIDELITY_UNJUDGED,
                "outcome": "DOCTOR_ATTENTION",
                "detail": (
                    f"the independent check returned no translation judgement for "
                    f"{len(outcome.presentation_fidelity_unjudged)} of {total} presented texts; "
                    "those translations are held as unverified, not judged inequivalent"
                ),
                "unjudged_texts": len(outcome.presentation_fidelity_unjudged),
                "presented_texts": total,
            })
        outcome.findings.extend(presentation_text_findings(
            {"presentations": views["review"]["languages"]}, outcome.presentation_issues))
        outcome.segment_seconds["presentations"] = round(time.monotonic() - presenting, 3)
        return views

    async def run(
        self,
        *,
        case_text: str,
        target_language: str,
        source_ids: Sequence[str] = (),
        source_texts: Mapping[str, str] | None = None,
        structured: dict[str, Any] | None = None,
        required_domains: Sequence[str] = (),
        subject: Mapping[str, Any] | None = None,
        report_progress: Any = None,
        accepted_withheld_label_lines: Sequence[str] = (),
        released_label_lines: Sequence[str] = (),
        known_identifiers: Sequence[str] = (),
        documents_not_attached: Sequence[int] = (),
        presentation_contract_version: str | None = None,
        held_for: Mapping[str, Any] | None = None,
        language_from_case: bool = False,
        generation_strategy: str | None = None,
    ) -> CandidateOutcome:
        """`subject` names who this plan is for: patient, clinic, job, doctor.
        `generation_strategy` (generation_strategy.py): three_stage (default) or the
        single_llm experiment; it chooses the stage list in `_run`.

        `language_from_case` (LANG-1): the request named no language and the
        patient has none recorded, so the requested presentation is the language
        ASSESS recognised the case history to be written in (case_language.
        case_written_language), decided from the first of the same three calls;
        `target_language` is used only when the case language is undetermined.

        `held_for` is the job's durable hold (jobs/ai_service_wait.latest_hold):
        the code its latest consecutive waits were for, the step each stopped
        at and how many there were. A job bound this attempt meets is reported
        as that hold when the hold spent it (doctor_draft.held_cause).

        `known_identifiers` are the patient's identity strings from the patient
        record (full name). They are used only to withhold those strings from
        every source before dispatch, and are never stored or sent.

        It is signed with the rest, so an approval cannot be carried from one
        patient to another. A run with no subject is a bench run; production
        callers pass one and a test asserts delivery refuses without it.
        """
        started = time.monotonic()
        from app.features.plan_generation.application import spend_ledger

        ledger_start = len(spend_ledger.totals().get("call_entries") or [])
        outcome = CandidateOutcome(
            disposition="PROCEED",
            artifact=None,
            policy_version=self._policy.policy_version,
            policy_hash=self._policy.policy_hash(),
        )
        if documents_not_attached:
            # NEVER-FAIL d34: admission left these attachments out (not this
            # patient's, missing, or without text) instead of refusing the
            # generation. Ids only; nothing of them was read or sent.
            ids = [str(int(item)) for item in documents_not_attached]
            outcome.findings.append(
                {
                    "kind": "clinical_document_not_attached",
                    "outcome": "DOCTOR_ATTENTION",
                    "detail": f"{len(ids)} attached document(s) were not used: document ids {ids}",
                    "document_ids": ids,
                }
            )
        requested_language = target_language
        # THE STAGE BUDGET READS THE CASE'S LANGUAGE (candidate 43, 2026-10-18). Under the
        # English-master contract target_language becomes "en" below, and the budget keyed
        # its measured seconds on it: the Russian and both Uzbek set-2 assessments were served
        # at medium with English seconds (staging run on 762eccf9: uz assessment timed out at
        # 118 s with 41,249 output tokens, GENERATION_DRAFT_JOB_LIMIT). The assessment reads the
        # case as written; its time scales with that language (_ASSESS_TIME_RATIO).
        self._budget_language = requested_language
        if presentation_contract_version is not None:
            from .plan_presentations import MASTER_CONTRACT
            if presentation_contract_version != MASTER_CONTRACT:
                raise ValueError("unsupported presentation contract")
            target_language = "en"
            outcome.presentation_master = True
        try:
            try:
                outcome = await self._run(
                    outcome,
                    started,
                    case_text,
                    target_language,
                    source_ids,
                    structured,
                    required_domains,
                    subject,
                    report_progress,
                    source_texts,
                    accepted_withheld_label_lines,
                    released_label_lines,
                    tuple(str(item) for item in known_identifiers if item),
                    generation_strategy=generation_strategy,
                )
            except LayerCallFailed as failed:
                # The failure never leaves this method as an exception, because the
                # caller`s handler is where an error would become permission.
                outcome.calls.extend(getattr(failed, "completed_calls", []))
                call = getattr(failed, "failed_call", None)
                if isinstance(call, StageCall):
                    outcome.calls.append(call)
                    # THE THREE-CALL CONTRACT HAS NO RETRY (owner, 2026-10-09):
                    # a paid call that reached the provider and failed is not
                    # bought again after a wait; the job ends with this cause.
                    outcome.paid_call_failed = call.logical_stage or None
                refused = _source_refusal_in(failed.__cause__)
                if refused is not None:
                    # A layer wrapped a source's grant refusal as an outage
                    # (e.g. REGISTRY_SOURCE_UNREACHABLE, which waits): it is a
                    # decision, delivered at once.
                    outcome = self._source_permission_refused(
                        outcome, refused, started, job_id=(subject or {}).get("job_id"))
                else:
                    if failed.decision.outcome != "HOLD":
                        outcome.technical_failure = technical_failure_summary(failed.__cause__)
                    outcome.context_overflow = _context_overflow(failed.__cause__)
                    outcome = self._stop(outcome, failed.decision, started)
            except PermissionError as error:
                # A SOURCE'S GRANT REFUSAL THIS RUN CANNOT DO WITHOUT. External
                # evidence never reaches here (it is an evidence gap,
                # application/evidence_gaps); any other consumer's refusal is
                # not an outage and is never waited out: a draft now, and the
                # operator alerted with the refusal's codes. Every other
                # authority failure (a lost claim, a missing context) is the
                # worker's to hold.
                refused = _source_refusal_in(error)
                if refused is None:
                    raise
                outcome = self._source_permission_refused(
                    outcome, refused, started, job_id=(subject or {}).get("job_id"))
            # NEVER-FAIL, THE ONE FUNNEL (application/doctor_draft.py): every
            # stop above leaves through here. One that waits for the AI service
            # is returned as it is; every other one becomes a signed draft for
            # the doctor that names what is missing and holds nothing unverified.
            from .doctor_draft import deliver_stop_as_draft

            outcome = deliver_stop_as_draft(
                outcome,
                target_language=target_language,
                subject=subject,
                policy_version=self._policy.policy_version,
                policy_hash=self._policy.policy_hash(),
                held_for=held_for,
            )
            requested_source = None
            if language_from_case:
                from .case_language import case_written_language

                case_language = case_written_language(outcome.case_input)
                requested_source = "case" if case_language else "case_undetermined"
                requested_language = case_language or requested_language
            if presentation_contract_version is not None and outcome.artifact is not None:
                from .plan_presentations import empty_presentations, make_master
                from .doctor_draft import is_doctor_draft

                master = make_master(outcome.artifact["plan"], outcome.presentation_registry_rows)
                views = empty_presentations(master, requested_language)
                typed = None
                if is_doctor_draft(outcome.artifact):
                    # A DRAFT IS DELIVERED IN THE READER'S LANGUAGE TOO. Its body is
                    # the server's typed cause, presented from its code in every
                    # locale with the English master kept as master; it used to be
                    # left "not_attempted", so the doctor read English and the
                    # job stamped 'en' over a uz-Cyrl request (staging 05d9d0e9).
                    from .doctor_draft import typed_texts
                    from .plan_presentations import typed_presentations

                    typed = typed_presentations(master, requested_language, typed_texts(outcome.artifact))
                if typed is not None:
                    views = typed
                elif not is_doctor_draft(outcome.artifact):
                    # A draft never buys presentation calls; a draft whose body is
                    # not all typed copy stays "not_attempted" (presentation_authority).
                    views = self._derived_presentations(outcome, master, requested_language)
                if requested_source is not None:
                    # Where the requested language came from, kept with the views it chose.
                    views["requested_language_source"] = requested_source
                outcome.artifact["clinical_master"] = master
                outcome.artifact["plan_presentations"] = views
                outcome.routing_meta = routing_summary(outcome)
                outcome.artifact["progress_phases"] = outcome.phases()
                outcome.artifact["artifact_signature"] = artifact_signature(outcome.artifact)
                outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome
        finally:
            # Finalize completed-call timing for every terminal return, including
            # clinical holds and technical failures. The successful artifact path
            # is not the owner of run telemetry: early exits bypass it.
            # This changes only outcome observation, never signed clinical content.
            for call in outcome.calls:
                key = f"llm:{call.operation or call.logical_stage}"
                # Verification's own key is already booked from the gather's wall
                # time above (Minor 1); summing its batches' latencies here too
                # would double it whenever they ran concurrently.
                if key in ("llm:verify_complete_artifact", "llm:recheck_repaired_artifact_paths",
                           *(f"llm:{stage}" for stage in PRESENTATION_STAGES)):
                    continue
                outcome.segment_seconds[key] = round(
                    outcome.segment_seconds.get(key, 0.0) + (call.latency_ms or 0) / 1000, 3
                )
            outcome.segment_seconds["unattributed"] = round(
                max(0.0, outcome.wall_seconds - sum(outcome.segment_seconds.values())), 3
            )

            # The leaf ledger sees failures and provider fallback attempts that
            # never become a StageCall response. Replays add no leaf entry.
            entries = (spend_ledger.totals().get("call_entries") or [])[ledger_start:]
            if entries:
                physical = [entry for entry in entries if entry.get("physical_call", True)]
                per_stage: dict[str, int] = {}
                for entry in physical:
                    stage = str(
                        entry.get("stage") or entry.get("generation_stage") or "unattributed"
                    )
                    if stage in (
                        "repair_rejected_artifact_paths",
                        "recheck_repaired_artifact_paths",
                    ):
                        stage = "verify_complete_artifact"
                    per_stage[stage] = per_stage.get(stage, 0) + 1
                outcome.physical_call_accounting = {
                    "physical_calls": len(physical),
                    "per_stage": per_stage,
                    "unknown_usage_calls": sum(
                        1
                        for entry in physical
                        if entry.get("input_tokens") is None
                        or entry.get("output_tokens") is None
                        or entry.get("estimated_cost_usd") is None
                    ),
                    "cost_is_partial": any(
                        entry.get("estimated_cost_usd") is None for entry in physical
                    ),
                    "estimated_cost_usd": sum(
                        float(entry.get("estimated_cost_usd") or 0) for entry in physical
                    ),
                    "input_tokens": sum(int(entry.get("input_tokens") or 0) for entry in physical),
                    "output_tokens": sum(
                        int(entry.get("output_tokens") or 0) for entry in physical
                    ),
                    "cache_read_tokens": sum(
                        int(entry.get("cache_read_tokens") or 0) for entry in physical
                    ),
                    "latency_ms": sum(int(entry.get("latency_ms") or 0) for entry in physical),
                }
                # AN ABORTED ATTEMPT SPENT REAL TIME. It never becomes a
                # StageCall, so `routing`, `segment_seconds` and the call budget
                # — all built from `outcome.calls` — could not see it, while
                # this accounting, built from the ledger, could. The two
                # disagreed on every run with a retry: job 1d637c7d spent 120 s
                # of its 375 s on an aborted layer-1 attempt that the artifact
                # never mentioned. Kept here, in the ledger's own terms, so
                # every other account can include it.
                outcome.aborted_attempts = [
                    {
                        "stage": str(
                            entry.get("stage") or entry.get("generation_stage") or "unknown"
                        ),
                        "outcome": str(entry.get("outcome") or "aborted"),
                        "latency_ms": int(entry.get("latency_ms") or 0),
                        "model": str(entry.get("model") or ""),
                        "estimated_cost_usd": entry.get("estimated_cost_usd"),
                    }
                    for entry in physical
                    if entry.get("aborted")
                ]
                # AND THE SECONDS THEY COST, here, where they are known. The
                # timeline is finalised before this block runs, so an abort's
                # time would otherwise sit in `unattributed` for ever.
                outcome.segment_seconds = attribute_aborted_seconds(
                    outcome.segment_seconds,
                    outcome.aborted_attempts,
                    outcome.wall_seconds,
                )

    async def _run(
        self,
        outcome: "CandidateOutcome",
        started: float,
        case_text: str,
        target_language: str,
        source_ids: Sequence[str],
        structured: dict[str, Any] | None,
        required_domains: Sequence[str],
        subject: Mapping[str, Any] | None = None,
        report_progress: Any = None,
        source_texts: Mapping[str, str] | None = None,
        accepted_withheld_label_lines: Sequence[str] = (),
        released_label_lines: Sequence[str] = (),
        known_identifiers: Sequence[str] = (),
        generation_strategy: str | None = None,
    ) -> "CandidateOutcome":
        """The stages of one generation, in order; the first that stops the run returns its outcome."""
        from .generation_strategy import DEFAULT_STRATEGY
        run = _RunState(
            strategy=generation_strategy or DEFAULT_STRATEGY,
            outcome=outcome,
            started=started,
            case_text=case_text,
            target_language=target_language,
            budget_language=self._budget_language,
            source_ids=source_ids,
            structured=structured,
            required_domains=required_domains,
            subject=subject,
            report_progress=report_progress,
            source_texts=source_texts,
            accepted_withheld_label_lines=accepted_withheld_label_lines,
            released_label_lines=released_label_lines,
            known_identifiers=known_identifiers,
        )
        from .generation_strategy import SINGLE_LLM
        three_stage = (
            self._prepare_sources,
            self._permit_dispatch,
            self._assess_case,
            self._privacy_after_assessment,
            self._apply_gate,
            self._offer_registry_rows,
            self._plan_evidence_searches,
            self._retrieve_evidence,
            self._author_plan,
        )
        # single_llm: the registry is searched from the case BEFORE the one request
        # (no model reads the case first); the request answers the assessment and the
        # plan together; the same acceptance, gates, grading, admission, independent
        # verification and binding follow, unchanged. No external literature is
        # retrieved in this arm (the request cannot cite what it was never given);
        # the independent verification judges every claim against what was supplied.
        single_llm = (
            self._prepare_sources,
            self._permit_dispatch,
            self._offer_registry_rows_from_case,
            self._author_single_request,
            self._assess_case,
            self._privacy_after_assessment,
            self._apply_gate,
            self._offer_registry_rows,
            self._plan_evidence_searches,
            self._retrieve_evidence,
            self._author_plan,
        )
        head = single_llm if run.strategy == SINGLE_LLM else three_stage
        for stage in (
            *head,
            self._grade_authored_body,
            self._hold_exercises_to_their_offer,
            self._admit_claims,
            self._verify_artifact,
            self._scope_repair,
            self._repair_and_recheck,
            self._withhold_unverified,
            self._settle_doctor_items,
            self._prune_and_grade,
            self._bind_demonstrations,
            self._account_run,
            self._review_final_plan,
            self._sign_artifact,
        ):
            with patient_identity_scope(known_identifiers):
                stopped = await stage(run)
            if stopped is not None:
                return stopped
        raise AssertionError("the final stage returns the outcome")

    async def _prepare_sources(self, run: _RunState) -> CandidateOutcome | None:
        """De-identify every source and refuse a patient-label line nobody resolved; no provider request yet."""
        accepted_withheld_label_lines = run.accepted_withheld_label_lines
        case_text = run.case_text
        known_identifiers = run.known_identifiers
        outcome = run.outcome
        released_label_lines = run.released_label_lines
        report_progress = run.report_progress
        source_ids = run.source_ids
        source_texts = run.source_texts
        started = run.started
        structured = run.structured
        # THE DIAL FOLLOWS THE LAYERS, AND THE LAYERS ARE WHAT RAN.
        #
        # Reported BEFORE each layer rather than after, so the screen shows
        # where the run IS rather than where it has been — a job that spends
        # four minutes in verification should say "verifying", not still say
        # "authoring". The names are C3 progress steps
        # (domain/progress_steps.PROGRESS_STEPS), which the job route maps to
        # the three phases the client draws.
        async def report(layer: str) -> None:
            outcome.reached_steps.append(layer)
            if report_progress is None:
                return
            try:
                await report_progress(layer)
            except Exception:  # noqa: BLE001
                # A progress write is not the generation. It has failed the
                # generation before, which is the wrong way round.
                logger.warning("candidate_progress_report_failed layer=%s", layer, exc_info=True)

        # DIRECT IDENTIFIERS NEVER LEAVE. Field classification decides which
        # FIELDS a provider may receive; it cannot see a name written inside the
        # case narrative. The same high-precision redaction the incumbent
        # applies is applied here, once, before anything is dispatched, so a
        # labelled name, identifier, email or phone is gone from every layer's
        # payload (Codex finding 2, 2026-09-05).
        await report("prepare_case")
        source_redactions: list[dict[str, Any]] = []
        from app.features.plan_generation.domain.patient_label_ambiguity import (
            ambiguous_label_keys,
            release_predicate,
            unresolved_label_keys,
        )

        # Lines the doctor confirmed hold no name or identifier are sent as
        # written; the predicate releases a line only while its exact text
        # still carries the released digest.
        release_line = release_predicate(released_label_lines)

        def prepare_source(text: str, source_id: str | None = None) -> str:
            redactions: list[dict] = []
            prepared = deidentify(
                text, keep_dates=True, redactions=redactions, release_label_line=release_line,
                known_identifiers=known_identifiers,
            )
            for item in redactions:
                # Only the de-identifier's fixed, nonclinical signal is carried.
                # No removed text, caller metadata or model output is admitted.
                reason = item.get("reason")
                if reason not in _SOURCE_PREPARATION_REASONS or item.get("clinical_content_may_have_been_withheld") is not True:
                    continue
                row = {"reason": reason, "clinical_content_may_have_been_withheld": True}
                if source_id is not None and source_id in source_ids:
                    row["source_id"] = source_id
                if row not in source_redactions:
                    source_redactions.append(row)
            return prepared

        raw_case_text = case_text
        case_text = prepare_source(case_text, str(source_ids[0]) if len(source_ids) == 1 else None)
        quote_sources = (
            {str(key): prepare_source(str(value), str(key)) for key, value in source_texts.items()}
            if source_texts is not None
            else {str(source_ids[0]): case_text} if source_ids else {}
        )
        if source_redactions:
            outcome.source_preparation_redactions = list(source_redactions)
        # A SOURCE THE DE-IDENTIFIER COULD NOT SEPARATE IS NOT A CASE. It was
        # replaced whole by "[REDACTED]" so nothing identifying left the server;
        # assessing that placeholder would present a plan as though the case had
        # been read. Stop before any provider request, as a technical failure.
        if any(row["reason"] == SOURCE_PREPARATION_FAILED for row in source_redactions):
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.LOCAL_RUNTIME_FAILURE,
                    "source preparation failed: a source could not be separated from identifiers; "
                    "no model request was sent",
                ),
                started,
            )
        # A PATIENT-LABEL LINE NOBODY RESOLVED IS NOT SENT. Admission refuses it
        # before a job exists (domain/patient_label_ambiguity.py); this is the
        # same check on the texts this run actually holds, so a job created by
        # any other path cannot dispatch it either. Keys only; no line content.
        label_sources = (
            source_texts if source_texts is not None
            else {str(source_ids[0]) if source_ids else "case_history": raw_case_text}
        )
        unresolved = unresolved_label_keys(label_sources, accepted_withheld_label_lines, released_label_lines)
        if unresolved:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.SOURCE_PREPARATION_UNRESOLVED,
                    f"{len(unresolved)} patient-label line(s) had no decision for their exact "
                    "text; no model request was sent",
                ),
                started,
            )
        # Count the lines actually sent on the doctor's attestation: a release
        # key that names no line in these texts released nothing.
        outcome.attested_label_lines = len(
            set(ambiguous_label_keys(label_sources)) & set(released_label_lines)
        )

        structured_assessment = assess_structured_data(
            narrative_words=len(case_text.split()),
            # The accepted record payload is consumed separately below; it
            # is not a complexity-counter argument to the routing function.
            **{key: value for key, value in (structured or {}).items() if key != "accepted_facts"},
        )
        run.case_text = case_text
        run.quote_sources = quote_sources
        run.report = report
        run.source_redactions = source_redactions
        run.structured_assessment = structured_assessment
        return None

    async def _permit_dispatch(self, run: _RunState) -> CandidateOutcome | None:
        """The bundle decides whether this provider may receive the dispatched fields, before the first byte leaves."""
        outcome = run.outcome
        started = run.started
        # ── PRIVACY BEFORE ANY DISPATCH ───────────────────────────────────
        # The case leaves this server in layer 1's payload. Whether THIS
        # provider may receive the fields that payload carries is a question the
        # bundle answers deterministically, and it is answered here, before the
        # first byte goes out. The previous order sent the case and blocked
        # afterwards, which is a block on paper (Codex finding 7a, 2026-09-05).
        permitted, privacy_findings = policy_engine.provider_dispatch_permitted(
            self._policy,
            provider=self._provider,
            classifications=[
                {"field": name, "classification": self._policy.classification_of(name)}
                for name in DISPATCHED_FIELDS
            ],
        )
        if not permitted:
            outcome.findings.extend(finding.as_dict() for finding in privacy_findings)
            outcome.disposition = "BLOCK"
            outcome.failure = fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION.value
            outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome
        return None

    async def _offer_registry_rows_from_case(self, run: _RunState) -> CandidateOutcome | None:
        """single_llm: the registry searched from the CASE, before the one request.

        No model has read the case yet, so the one need is the case itself
        (its first MAX_NEED_QUERY_CHARS, the bound every need obeys), searched
        by the existing retrieval (vector first, then lexical; no term is
        composed). The offer is recorded exactly as the three_stage offer is,
        so the author contract, the gap re-search and the diagnostics read it
        unchanged. The request's own assessment is accepted afterwards.
        """
        from .pipeline.registry_orchestration import MAX_NEED_QUERY_CHARS
        from .generation_strategy import SINGLE_REQUEST_STAGE
        case_text = run.case_text
        query = " ".join(str(case_text).split())[:MAX_NEED_QUERY_CHARS]
        run.assessment = {
            "retrieval_needs": [{"need_id": "case", "query": query, "origin_ids": [],
                                 "need_level": "activity", "fact_ids": []}],
            "registry_targeting": {},
            "evidence_queries": [],
        }
        run.structured_assessment = None
        # What _assess_case records for the stages after it, set here because the
        # offer and the request come before it in this arm.
        run.signal = opening_signal(len(case_text.split()), run.structured)
        run.original_sources = dict(run.quote_sources or {})
        run.outcome.logical_stages += (SINGLE_REQUEST_STAGE,)
        stopped = await self._offer_registry_rows(run)
        return stopped

    async def _author_single_request(self, run: _RunState) -> CandidateOutcome | None:
        """single_llm: the one generative request answers the assessment and the plan together."""
        from .generation_strategy import SINGLE_REQUEST_STAGE
        from .llm_functions import (
            FUNCTION_CONTRACTS, single_request_schema, with_four_language_texts,
            AUTHOR_PRESENTATION_TEXTS_PROMPT,
        )
        case_text = run.case_text
        outcome = run.outcome
        report = run.report
        source_ids = run.source_ids
        source_redactions = run.source_redactions
        started = run.started
        structured = run.structured
        target_language = run.target_language
        by_need = run.by_need
        candidates = run.candidates
        signal = run.signal
        original_sources = run.original_sources
        await report(SINGLE_REQUEST_STAGE)
        vocabulary = await self._vocabulary()
        budget = self._log_effort_cap(SINGLE_REQUEST_STAGE, budget_for(
            SINGLE_REQUEST_STAGE, signal, language=run.budget_language or target_language,
            remaining_job_seconds=generation_seconds_remaining(self._generation_deadline),
            author_model_fixed=self._author_model_fixed,
            effort_seconds=self._effort_seconds_by_stage.get(SINGLE_REQUEST_STAGE),
            effort_headroom=self._effort_headroom,
        ))
        quote_allowance = min(8192, math.ceil(len(case_text.encode("utf-8")) / 3))
        budget = dataclasses_replace(budget, max_output_tokens=min(65536, budget.max_output_tokens + quote_allowance))
        assessment_wire = assessment_schema(
            source_ids, allow_no_external_queries=self._execution.minimum_evidence,
            explicit_need_states=self._execution.explicit_need_states,
        )
        author_wire = dict(author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, by_need) if by_need else GROUNDED_REHAB_PLAN_SCHEMA)
        presenting: list[dict[str, str]] = []
        if outcome.presentation_master:
            from .plan_presentations import PRESENTATION_TOKEN_EXPANSION
            author_wire = with_four_language_texts(author_wire)
            presenting = [{"type": "text", "text": AUTHOR_PRESENTATION_TEXTS_PROMPT}]
            expansion = 1.0 + sum(PRESENTATION_TOKEN_EXPANSION.values())
            budget = dataclasses_replace(budget, max_output_tokens=min(
                65536, math.ceil(budget.max_output_tokens * (1 + 0.35 * expansion))))
        wire_schema = single_request_schema(assessment_wire, author_wire)
        contract = FUNCTION_CONTRACTS[LLMFunction.AUTHOR_COMPLETE_PLAN_SINGLE_REQUEST]
        payload: dict[str, Any] = {
            "case": case_text,
            "source_ids": list(source_ids),
            "target_language": target_language,
            "registry_vocabulary": dict(vocabulary),
            "original_sources": dict(original_sources or {}),
            "evidence": [],
            **(
                self._author_registry_context(by_need, candidates, target_language,
                                              reviewed_locales=bool(outcome.presentation_master))
                if by_need
                else {"registry_candidates": [
                    self._candidate_row(item, target_language, reviewed_locales=bool(outcome.presentation_master))
                    for item in candidates]}
            ),
        }
        accepted_facts = list((structured or {}).get("accepted_facts") or [])
        if accepted_facts:
            payload["already_accepted_facts"] = list(accepted_facts)
        response = await self._call(
            LLMRequest(
                system=[
                    {"type": "text", "text": contract.system_prompt},
                    *presenting,
                    {"type": "text", "text": self._policy_block()},
                    *_source_preparation_context(source_redactions),
                ],
                user_message=_static_first(payload, ("registry_vocabulary", "target_language")),
                tool_schema=wire_schema,
                tool_name=contract.tool_name,
                max_output_tokens=budget.max_output_tokens,
                thinking_effort=budget.thinking_effort,
                routing_tier=budget.routing_tier,
                deadline_s=budget.deadline_s,
                generation_stage=SINGLE_REQUEST_STAGE,
                complexity_class=signal.complexity_class,
                technical_attempt_limit=1,
            )
        )
        answer = response.tool_input if isinstance(response.tool_input, dict) else {}
        call = self._record(SINGLE_REQUEST_STAGE, 0, response)
        outcome.calls.append(call)
        assessment = answer.get("assessment")
        author = answer.get("author")
        if not isinstance(assessment, dict) or not isinstance(author, dict):
            return self._stop(
                outcome,
                fp.decide(fp.FailureKind.MISSING_REQUIRED_FIELDS,
                          "single request: the answer did not carry both an assessment and an authored plan"),
                started,
            )
        # Each part is validated against EXACTLY the wire schema it was generated
        # under (the combined request was checked as one by the provider); a
        # failure stops here with the same typed cause a dispatched layer gives.
        # Server-owned plan keys (llm_functions.SERVER_OWNED_PLAN_KEYS) are never the
        # model's to send: _author_plan writes them from the server; a provider that
        # echoes them is not judged by them.
        from .llm_functions import SERVER_OWNED_PLAN_KEYS
        for key in SERVER_OWNED_PLAN_KEYS:
            (author.get("plan") if isinstance(author.get("plan"), dict) else {}).pop(key, None)
        for name, part, wire in (("assessment", assessment, assessment_wire), ("author", author, author_wire)):
            failure = fp.assess_model_output(payload=part, schema=wire)
            if failure is not None:
                return self._stop(outcome, fp.decide(fp.FailureKind.MISSING_REQUIRED_FIELDS,
                                                      f"single request, {name} part: {failure.detail[:200]}"), started)
        run.single_assessment = assessment
        run.single_author = author
        run.single_call = call
        run.single_checked = True
        return None

    async def _assess_case(self, run: _RunState) -> CandidateOutcome | None:
        """Layer 1: one reading of the case, graded on the raw answer; an unquotable fact is dropped, not the plan."""
        case_text = run.case_text
        outcome = run.outcome
        quote_sources = run.quote_sources
        report = run.report
        source_ids = run.source_ids
        source_redactions = run.source_redactions
        started = run.started
        structured = run.structured
        target_language = run.target_language
        # ── LAYER 1: ASSESS ───────────────────────────────────────────────
        signal = opening_signal(len(case_text.split()), structured)
        accepted_facts = list((structured or {}).get("accepted_facts") or [])
        from .generation_strategy import SINGLE_LLM
        if getattr(run, "strategy", None) == SINGLE_LLM:
            # The one request already answered (_author_single_request): its
            # assessment part is accepted here exactly as a dispatched one.
            assessment, call, assessment_checked = run.single_assessment, run.single_call, bool(run.single_checked)
        else:
            await report(LLMFunction.ASSESS_PATIENT_CONTEXT.value)
            assessment, call, assessment_checked = await self._assess(
                case_text, source_ids, target_language, signal, accepted_facts,
                source_redactions=source_redactions, budget_language=run.budget_language,
            )
            outcome.calls.append(call)
            outcome.logical_stages += (LLMFunction.ASSESS_PATIENT_CONTEXT.value,)
        outcome.accepted_facts_supplied = len(accepted_facts)
        # REQUIREMENT 2: each source's language, from the same call (no new one).
        from .case_language import case_input_provenance

        outcome.case_input = case_input_provenance(
            (assessment or {}).get("source_languages") if isinstance(assessment, dict) else None,
            run.quote_sources or {},
        )
        await report("check_readiness")
        assessment = normalise_data_quality(assessment)
        layer_one_schema = assessment_schema((), allow_no_external_queries=self._execution.minimum_evidence, explicit_need_states=self._execution.explicit_need_states)
        # NEVER-FAIL d4 (B2B): a FACT that breaks the schema or cites a source
        # the server never supplied is dropped with a Doctor Attention finding;
        # the rest of the answer is graded as before. Any other schema or id
        # fault still stops the run below.
        if isinstance(assessment, dict):
            from .partial_delivery import bad_fact_indexes, invalid_facts_finding, without_facts

            # An answer the recovery wrapper already validated against the
            # bound wire schema satisfies this unbound one (it only adds id
            # enums): its schema is not checked again (HX F-G14); membership is.
            bad_facts = bad_fact_indexes(
                assessment, None if assessment_checked else layer_one_schema, source_ids
            )
            if bad_facts:
                finding = invalid_facts_finding(assessment, bad_facts)
                finding.pop("subjects", None)  # before quarantine: no fact text in a finding
                outcome.findings.append(finding)
                assessment = without_facts(assessment, bad_facts)
        # Schema and id membership are graded on the RAW answer; the privacy
        # rows are graded after quarantine below, because a sub-field layer 1
        # could not classify is withheld, not a reason to refuse the answer.
        failure = fp.assess_model_output(
            payload=assessment,
            # Membership is checked immediately below so invented IDs retain
            # their precise error classification instead of a schema error.
            schema=None if assessment_checked else layer_one_schema,
            # EVERY id layer 1 can name, not just the facts': acute findings,
            # evidence queries and contradictions all cite sources, and an
            # invented one anywhere poisons the answer (Codex finding 4).
            referenced_ids=ids_referenced_by_assessment(assessment),
            supplied_ids=list(source_ids),
        )
        if failure is not None:
            return self._stop(outcome, failure, started)

        # The narrative currently arrives as one source. Additional document
        # ids are not evidence that their text was actually supplied here.
        assessment["_source_preparation_redactions"] = list(source_redactions)
        quote_issues = validate_assessed_fact_source_quotes(
            assessment.get("facts") or [], quote_sources
        )
        # A SLIPPED QUOTATION IS ALIGNED, NOT BOUGHT AGAIN. Finding the span of
        # a text that a near-copy came from is string work, and it used to cost
        # a whole extra provider call — `source_quote_recovery`, a fourth
        # semantic layer the architecture does not have. Staging job d51540bf
        # (Uzbek Cyrillic, build c2c7133, 2026-09-07) paid 9.5 s and a full
        # dispatch for exactly one fact whose quotation had lost a comma.
        #
        # `align_source_quote` returns a VERBATIM SPAN OF THE SOURCE or nothing,
        # and refuses any alignment that would add, drop or change a number, so
        # the worst it can do is decline — after which the fact is dropped and
        # disclosed exactly as before.
        if quote_issues:
            assessment, aligned_paths = align_assessment_quotes(
                assessment, quote_sources, quote_issues
            )
            if aligned_paths:
                quote_issues = validate_assessed_fact_source_quotes(
                    assessment.get("facts") or [], quote_sources
                )
                outcome.findings.append(
                    {
                        "kind": "fact_source_quote_aligned",
                        "outcome": "PROCEED",
                        "paths": list(aligned_paths),
                        "subjects": subjects_for(list(aligned_paths), facts=assessment.get("facts") or []),
                        "detail": (
                            f"{len(aligned_paths)} quotation(s) realigned to their own source "
                            "span without a provider call; no number changed."
                        ),
                    }
                )
        preview, quarantined_fields = self._quarantine_identifiers(assessment)
        preview.pop("_quarantined_value_redactions", None)  # counted once, at the real quarantine
        if preview.get("_quarantined_value_echo"):
            # Public HOLD explanations are downstream content too. A privacy
            # stop takes precedence before either normal or quote-recovery
            # branches can project forbidden values into clinical details.
            outcome.privacy_quarantined = list(quarantined_fields)
            outcome.disposition = "BLOCK"
            outcome.failure = fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION.value
            outcome.findings.append(
                {
                    "rule_kind": "PRIVACY_RESIDUAL_IDENTIFIER",
                    "detail": "A quarantined value remains in assessment content; source preparation requires review.",
                }
            )
            self._name_acute_signal_under_privacy_stop(outcome, preview)
            outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome
        outcome.clinical_hold_details = project_clinical_hold_details(
            preview,
            source_texts=quote_sources,
            policy_text=self._policy_block(),
        )
        if quote_issues:
            early_gate = self._gate(preview, source_ids)
            # A CLINICAL concern is not answered here any more: it is carried to
            # the main gate below and becomes the plan's review state. Only a
            # non-clinical stop (privacy, integrity) still ends the run here.
            if early_gate.disposition != "PROCEED" and not is_clinical_hold(
                early_gate.disposition, [finding.as_dict() for finding in early_gate.findings]
            ):
                # A clinical stop is answered before anything else is spent on
                # the quotations.
                outcome.findings.extend(finding.as_dict() for finding in early_gate.findings)
                outcome.disposition = early_gate.disposition
                outcome.failure = "assessment_safety_hold"
                proposed_hold = str(preview.get("proposed_disposition") or "").upper()
                if proposed_hold in {"HOLD", "BLOCK"}:
                    outcome.findings.append(
                        {
                            "rule_kind": "MODEL_PROPOSED_DISPOSITION",
                            "detail": str(preview.get("disposition_reason") or "").strip(),
                            "subject": str(preview.get("proposed_disposition")),
                            # The finding's grade is the disposition proposed (gap 3).
                            "disposition": proposed_hold,
                        }
                    )
                outcome.wall_seconds = round(time.monotonic() - started, 3)
                return outcome
            # TWO TECHNICAL STOPS STOOD HERE AND BOTH EXISTED TO PROTECT THE
            # QUOTATION-RECOVERY CALL — one refusing to resend a narrative that
            # still held a quarantined identifier, one refusing a second Call-1
            # recovery. Nothing is resent any more and no allowance is consumed,
            # so both of them could only turn an unquotable fact back into the
            # TECHNICAL_FAILURE this whole path exists to prevent (uz-cyrl jobs
            # 61fdb3ae and b4332387 died exactly that way). A quotation that
            # cannot be aligned falls through to being dropped and disclosed,
            # below, with every other fact keeping its verified quote.
            if quarantined_fields:
                outcome.privacy_quarantined = list(quarantined_fields)
        if quote_issues:
            # A FACT THAT CANNOT BE QUOTED IS DROPPED. THE PLAN IS NOT.
            #
            # This returned MISSING_REQUIRED_FIELDS — a TECHNICAL_FAILURE — so
            # one unverifiable quote out of thirty facts cost the doctor the
            # whole rehabilitation and gave them no clinical reason for it
            # (uz-cyrl jobs 61fdb3ae on c96fa36 and b4332387 on ebde4bb: the
            # same death twice, across a typography fix that made it rarer
            # without removing the class).
            #
            # The check answers one question: did this fact come from the text
            # the doctor supplied. A fact that fails it is NOT ADMITTED — it
            # leaves the assessment, so nothing downstream can cite it, which
            # is stricter than keeping it and is what the check is for. Every
            # other fact still carries its verified quote.
            #
            # If what remains is not enough to plan safely, that is decided
            # where it belongs: REQUIRED_FACT_MISSING fires on the reduced set
            # and produces a clinical HOLD that NAMES the missing fact.
            outcome.findings.extend(
                {
                    "kind": "fact_source_quote_invalid",
                    **item,
                    "subjects": subjects_for(
                        [str(item.get("path") or "")], facts=assessment.get("facts") or []
                    ),
                }
                for item in quote_issues
            )
            unverifiable: set[int] = set()
            for item in quote_issues:
                found = re.search(r"facts\[(\d+)\]", str(item.get("path") or ""))
                if found:
                    unverifiable.add(int(found.group(1)))
            facts = list(assessment.get("facts") or [])
            dropped = [facts[index] for index in sorted(unverifiable) if index < len(facts)]
            if dropped:
                assessment = {
                    **assessment,
                    "facts": [
                        fact for index, fact in enumerate(facts) if index not in unverifiable
                    ],
                }
                outcome.findings.append(
                    {
                        "kind": "unverifiable_facts_withheld",
                        "outcome": "PROCEED",
                        "detail": (
                            f"{len(dropped)} extracted fact(s) did not quote the supplied text "
                            "verbatim and were not admitted; the plan was written without them"
                        ),
                        "paths": [f"facts[{index}]" for index in sorted(unverifiable)],
                        "subjects": subjects_for([f"facts[{index}]" for index in sorted(unverifiable)], facts=facts),
                    }
                )
                # The finding above IS the disclosure: it names each fact as
                # its subject and reaches the doctor. A line appended to
                # `disclosed_absences` here was reassigned away before any
                # reader saw it, and called an unconfirmed fact an absence
                # (ledger C1-5).
                quote_issues = []
        if quote_issues:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    f"{len(quote_issues)} extracted fact(s) did not cite verbatim supplied source text",
                ),
                started,
            )

        # THE SEX EACH SOURCE STATES IS COMPARED BY THE SERVER (D1). Staging
        # ARDS 100cedf4: the case said male, the submitted field said female,
        # and only the author's prose noticed. Two sources stating different
        # sexes are a record conflict the doctor resolves.
        from .patient_sex import sex_conflict_findings

        outcome.patient_sex_by_source, sex_findings = sex_conflict_findings(assessment, quote_sources)
        outcome.findings.extend(sex_findings)

        # A literal quotation is verified for membership only. Never promote
        # the assessor's paraphrase or semantic labels to source authority.
        # This marker is server-owned: the closed assessment schema rejects it
        # from the provider, and it is set before accepted records are merged.
        assessment = {**assessment, "facts": [
            {**fact, SOURCE_MEMBERSHIP_ONLY: True}
            for fact in assessment.get("facts") or []
        ]}
        # PL-2 (owner decision): Call 1's phasing answer reaches the author
        # only when every id it cites is one this episode supplied; a phase row
        # keeps only supplied ids. Never a template, never a server default.
        need = assessment.get("progression_need")
        supplied = {str(item) for item in source_ids}
        if (
            isinstance(need, dict)
            and need.get("source_ids")
            and {str(item) for item in need.get("source_ids") or []} <= supplied
        ):
            assessment["_progression_need"] = {
                "phased": bool(need.get("phased")),
                "reason": str(need.get("reason") or ""),
                "source_ids": [str(item) for item in need.get("source_ids") or []],
                "phases": [
                    {
                        "purpose": str(row.get("purpose") or ""),
                        "source_ids": [str(i) for i in row.get("source_ids") or [] if str(i) in supplied],
                    }
                    for row in need.get("phases") or []
                    if isinstance(row, dict) and str(row.get("purpose") or "").strip()
                ],
            }

        # THE BUDGET IS RE-DECIDED FROM WHAT THE CASE TURNED OUT TO CONTAIN.
        #
        # Length alone chose the budget before anything had been read, which is
        # how a short case listing fourteen medications got a small one and a
        # long but simple narrative got a large one. Everything downstream is
        # sized from the counts the assessment actually returned.
        if accepted_facts:
            # The record's own facts and the ones layer 1 extracted are one set
            # from here on: the author and the verifier must see the whole
            # patient, not the half that happened to be in prose.
            assessment["facts"] = list(accepted_facts) + list(assessment.get("facts") or [])
        signal = CaseSignal.from_assessment(assessment, case_words=len(case_text.split()))
        outcome.complexity_class = signal.complexity_class
        outcome.budget_drivers = signal.complexity_drivers
        run.assessment = assessment
        run.call = call
        run.signal = signal
        return None

    async def _privacy_after_assessment(self, run: _RunState) -> CandidateOutcome | None:
        """Withhold the fields layer 1 classified as identifiers, and their spans in the sources; never abandon a clean case."""
        assessment = run.assessment
        outcome = run.outcome
        quote_sources = run.quote_sources
        started = run.started
        # ── privacy AFTER layer 1: quarantine, do not abandon ────────────
        # The bundle authorised the `case` field for this provider before the
        # first byte left (above). What layer 1 now reports about fields it
        # found INSIDE that case is information the server acts on exactly:
        # a field classified as an identifier, or one nobody classified, has
        # its facts withheld from layers 2 and 3 and is recorded — it is never
        # forwarded again. Blocking the whole run here protected nothing (the
        # case had gone) and abandoned a clean, name-free case because the
        # model labelled age, occupation and dates as identifiers (staging job
        # 7e1cebfe, 2026-09-05). Fields the bundle itself dispatches keep the
        # gate's semantics, and the bundle's classification still outranks the
        # model's for any field it names.
        before_quarantine = assessment
        assessment, quarantined = self._quarantine_identifiers(assessment)
        # Call 1 is a selective projection, not the authoritative record. Keep
        # source context for authorship and independent verification, while
        # never reintroducing facts this privacy boundary just withheld.
        original_sources = dict(quote_sources)
        retained_facts = assessment.get("facts") or []
        private_spans = set()
        for fact in before_quarantine.get("facts") or []:
            if fact in retained_facts:
                continue
            value = str(fact.get("value") or "").strip()
            quote = str(fact.get("source_quote") or "").strip()
            # A source quotation may contain both the identifier and a clinical
            # observation. Redact the identified value, not that whole sentence.
            # When the quoted spelling cannot be located from the value, keep
            # the conservative quote quarantine rather than expose an identifier.
            if value:
                private_spans.add(value)
            if quote and (not value or not re.search(
                r"(?<!\w)" + r"\s+".join(re.escape(part) for part in value.split()) + r"(?!\w)",
                quote, flags=re.IGNORECASE,
            )):
                private_spans.add(quote)
        for span in sorted(private_spans, key=len, reverse=True):
            pattern = re.compile(
                r"(?<!\w)" + r"\s+".join(re.escape(part) for part in span.split()) + r"(?!\w)",
                re.IGNORECASE,
            )
            original_sources = {
                source_id: pattern.sub("[REDACTED]", text)
                for source_id, text in original_sources.items()
            }
        residual_identifier = bool(assessment.pop("_quarantined_value_echo", False))
        redactions = int(assessment.pop("_quarantined_value_redactions", 0) or 0)
        if redactions and not residual_identifier:
            from .partial_delivery import redaction_finding

            outcome.findings.append(redaction_finding(redactions))
        if quarantined:
            outcome.privacy_quarantined = list(quarantined)
            outcome.findings.append(
                {
                    "rule_kind": "PRIVACY_FIELD_QUARANTINED",
                    "subject": ", ".join(quarantined),
                    "detail": "classified as identifier or unclassified by layer 1; facts under "
                    "these fields were withheld from layers 2 and 3 and never forwarded",
                    "policy_rule_id": "provider_privacy_policies",
                }
            )
        if residual_identifier:
            # Removing a fact does not remove copies of its value in evidence
            # questions or other model-authored metadata. Do not rewrite a
            # clinical query or guess a redaction; stop before any retrieval or
            # downstream provider sees the remaining forbidden value.
            outcome.disposition = "BLOCK"
            outcome.failure = fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION.value
            outcome.findings.append(
                {
                    "rule_kind": "PRIVACY_RESIDUAL_IDENTIFIER",
                    "detail": "A quarantined value remains in downstream assessment content; source preparation requires review.",
                }
            )
            self._name_acute_signal_under_privacy_stop(outcome, assessment)
            outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome

        # The rows that remain name the dispatched fields (or fields the model
        # classified as clinical); an UNKNOWN among THOSE is still a refusal.
        remaining = fp.assess_model_output(
            payload=assessment,
            # The raw new assessment was fully validated above. Previously
            # accepted structured facts need not have narrative quotations.
            schema={},
            classifications=assessment.get("field_classifications") or [],
        )
        if remaining is not None:
            if remaining.kind is fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION:
                # A privacy stop before the gate: grade the acute findings
                # first, as at the residual-identifier stops (R1b).
                self._name_acute_signal_under_privacy_stop(outcome, assessment)
            return self._stop(outcome, remaining, started)
        run.assessment = assessment
        run.original_sources = original_sources
        return None

    async def _apply_gate(self, run: _RunState) -> CandidateOutcome | None:
        """The deterministic gate: a clinical concern becomes the plan's review state, any other stop ends the run."""
        assessment = run.assessment
        outcome = run.outcome
        signal = run.signal
        source_ids = run.source_ids
        started = run.started
        target_language = run.target_language
        # ── the deterministic gate ────────────────────────────────────────
        # Presentation is copied only after privacy quarantine. It cannot
        # alter the disposition; the existing gate below remains authoritative.
        quality = assessment.get("data_quality") or {}
        # Membership-checked quotations are displayed verbatim; model labels
        # remain explicitly unverified and cannot become temporal truth in UI
        # or subsequent Patient360 storage merely by surviving this projection.
        outcome.case_facts = doctor_source_facts(assessment)
        outcome.assessment_presentation = {
            "output_language": target_language,
            "required_clinician_inputs": list(blocking_missing_facts(quality)),
            "clinical_data_conflicts": [
                str(row.get("detail") or "")
                for row in quality.get("contradictions") or []
                if isinstance(row, dict) and str(row.get("detail") or "").strip()
            ],
            "uncertainty": list(quality.get("stale_or_uncertain") or []),
            "disposition_reason": str(assessment.get("disposition_reason") or "")
            if str(assessment.get("proposed_disposition") or "").upper() in {"HOLD", "BLOCK"}
            else "",
        }
        gate = self._gate(assessment, source_ids)
        outcome.findings.extend(finding.as_dict() for finding in gate.findings)
        outcome.disposition = gate.disposition
        # THE MODEL'S OWN HOLD CARRIES ITS REASON. The engine honours a model
        # that proposes HOLD/BLOCK (an alarm raised is information), but a hold
        # with no policy finding behind it reached the doctor as a generic
        # "confirm the context". The stated reason becomes a finding, so the
        # question the doctor sees is the one the model actually asked.
        proposed = str(assessment.get("proposed_disposition") or "").upper()
        if proposed in {"HOLD", "BLOCK"} and gate.disposition != "PROCEED":
            proposed_hold = proposed
            outcome.findings.append(
                {
                    "rule_kind": "MODEL_PROPOSED_DISPOSITION",
                    "subject": proposed,
                    # The finding's grade is the disposition proposed (gap 3).
                    "disposition": proposed_hold,
                    "detail": str(assessment.get("disposition_reason") or "").strip()
                    or "layer 1 proposed this disposition without stating a reason",
                    "policy_rule_id": "assessment:proposed_disposition",
                }
            )
        # MISSING SAFETY INFORMATION IS NOT SOLVED BY A LARGER BUDGET.
        reconcile = hold_rather_than_spend(signal)
        if reconcile is not None:
            kind = (
                fp.FailureKind.ACUTE_RISK_UNRESOLVED
                if signal.unresolved_acute_count and not signal.missing_required_count
                else fp.FailureKind.REQUIRED_FACT_MISSING
                if hasattr(fp.FailureKind, "REQUIRED_FACT_MISSING")
                else fp.FailureKind.MISSING_REQUIRED_FIELDS
            )
            # STRICTER OF THE TWO, never an assignment. This overwrote the
            # gate's disposition, so a case the policy bundle required to be
            # BLOCKED was recorded as merely HELD whenever the budget reconciler
            # also fired — the reconciler answering a question the gate had
            # already answered, in the less strict direction. Today both stop
            # the run, so nothing shipped; a softening that is currently
            # harmless is still a softening.
            #
            # WHAT a missing fact COSTS is a clinical judgement, so the bundle
            # says it. This line read a hardcoded "HOLD" and consulted no
            # policy at all — the one piece of clinical determinism left in a
            # module whose whole premise is "clinical meaning as DATA, never as
            # code" (policy/bundle.py). `engine.py` already grades the gate's
            # own REQUIRED_FACT_MISSING from this same key; the reconciler
            # disagreeing with the gate about the same rule was the defect.
            #
            # The default stays HOLD, so a bundle that says nothing behaves
            # exactly as before. An unresolved ACUTE signal keeps its hardcoded
            # stop: the gate grades those per category through
            # `uncertain_disposition`, and this is the second net under them.
            if kind is fp.FailureKind.REQUIRED_FACT_MISSING:
                required = str(
                    self._policy.acute_disposition_rules.get("REQUIRED_FACT_MISSING", "HOLD")
                )
            else:
                required = "HOLD"
            outcome.disposition = _stricter(outcome.disposition, required)
            # A run that PROCEEDS has no failure to report. The absences still
            # travel: the finding below names them, `disclosed_absences` lists
            # them, and the author plans around them. Setting `failure` anyway
            # would label a delivered plan with the reason it was nearly not.
            if required != "PROCEED":
                outcome.failure = kind.value
            # NAME WHAT IS MISSING. "5 required fact(s) missing" gave the
            # clinician a count and no question (job 853edf65); the names are
            # in layer 1's answer, so they travel with the finding.
            missing = blocking_missing_facts(assessment.get("data_quality") or {})
            unresolved = [
                str(row.get("rule_id") or "")
                for row in (assessment.get("acute_findings") or [])
                if isinstance(row, dict) and str(row.get("state") or "").upper() == "UNCERTAIN"
            ]
            detail = reconcile
            if missing:
                detail += " — missing: " + "; ".join(missing[:8])
            if unresolved:
                detail += " — unresolved acute signals: " + "; ".join(
                    u for u in unresolved[:6] if u
                )
            finding = fp.decide(kind, detail).as_dict()
            if missing and not unresolved:
                finding["clinician_requests"] = list(missing)
            outcome.findings.append(finding)
        outcome.disclosed_absences = disclosed_missing_facts(assessment.get("data_quality") or {})
        # GENERATE BROADLY, WARN PRECISELY (owner rule, 2026-09-29).
        #
        # A clinical HOLD or BLOCK used to end the run here with one call and no
        # plan: any acute finding (the draft bundle's empty taxonomy grades every
        # one as UNKNOWN_RULE_ID -> HOLD), a contradiction, a missing stability
        # fact or the model's own HOLD. The doctor received a question and
        # nothing to review. The concern is now the plan's review state:
        # the full clinician-facing plan is authored and verified, it carries
        # the first call's own quote-backed explanation, and a current acute
        # condition keeps the plan from any patient until the doctor records
        # that activation is permitted (approval_use_case). Privacy and
        # integrity stops are not clinical and still stop.
        gate_disposition = outcome.disposition
        outcome.safety_review = build_safety_review(
            assessment=assessment,
            gate_disposition=gate_disposition,
            hold_details=outcome.clinical_hold_details,
            blocking_missing_facts=blocking_missing_facts(assessment.get("data_quality") or {}),
            target_language=target_language,
            source_bound_localization=True,
        )
        clinical_hold = is_clinical_hold(gate_disposition, outcome.findings)
        # N2: a review state other than NORMAL is always one decision row.
        # The row was written only when the gate graded HOLD/BLOCK, so an
        # UNCERTAIN current-acute judgement under a PROCEED gate reached
        # DOCTOR_ATTENTION with nothing the doctor had to decide on.
        # Only a run that goes on to author a plan carries the row; a run
        # that still stops here is a hold, not a plan under review.
        if clinical_hold or (
            outcome.disposition == "PROCEED"
            and outcome.safety_review.get("state") not in (None, "", "NORMAL")
        ):
            outcome.findings.append(
                {
                    "kind": "clinical_safety_review",
                    "outcome": "PROCEED",
                    "subject": outcome.safety_review["state"],
                    "detail": (
                        f"the gate graded this case {gate_disposition}; the plan is generated "
                        f"for the doctor with review state {outcome.safety_review['state']}"
                    ),
                }
            )
        if clinical_hold:
            outcome.disposition = "PROCEED"
            outcome.failure = None
        if outcome.disposition != "PROCEED":
            outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome

        # FACTS GET IDENTITIES THE AUTHOR CAN CITE. The author is told to cite
        # patient_fact_id, but an assessed fact carried only its source_id, so
        # the model invented fact ids and the membership gate refused dozens of
        # true statements at admission (staging chain 3ada86e1 -> 3929261c,
        # 2026-09-05). Assigned by the server, after the gate, in order.
        assessment = with_fact_ids(assessment)
        # The server's own disclosure sentences speak the plan's language (C7-7).
        assessment["_disclosure_language"] = target_language
        assessment["_required_context_disclosures"] = conflict_disclosure_sources(outcome.findings)
        assessment["_required_context_disclosures"].extend(
            safety_review_disclosures(outcome.safety_review)
        )
        # The author writes FOR the review state: a plan for a patient with a
        # current acute concern is the clinician-facing plan appropriate to that
        # context, not an abstention. Only the state, reason and the named
        # concerns travel; the quotations stay with the artifact.
        assessment["_clinical_safety_review"] = {
            "state": outcome.safety_review.get("state"),
            "reason": outcome.safety_review.get("reason"),
            "concerns": [
                {key: row.get(key) for key in ("rule_id", "state", "concern", "required_action")}
                for row in outcome.safety_review.get("concerns") or []
            ],
        }
        # Successful artifacts publish only independently verified translations.
        # Held assessments return above without a new author/translation call.
        outcome.disclosed_absences = []
        run.assessment = assessment
        return None

    async def _offer_registry_rows(self, run: _RunState) -> CandidateOutcome | None:
        """The registry rows offered to the author, per need, in the plan language."""
        from .generation_strategy import SINGLE_LLM
        if getattr(run, "strategy", None) == SINGLE_LLM and getattr(run, "by_need", None) is not None:
            # The rows were offered from the case before the one request
            # (_offer_registry_rows_from_case); the request has already chosen.
            return None
        assessment = run.assessment
        outcome = run.outcome
        report = run.report
        signal = run.signal
        target_language = run.target_language
        await report("match_exercises")
        registry_started = time.monotonic()
        # WHAT THE CATALOGUE WAS ASKED FOR. One case, four languages, and the
        # Russian run of 2026-09-06 came back with cardiology rows for a stroke
        # (job b5047e27). The request that produced that pool was invisible.
        targeting = assessment.get("registry_targeting") or {}
        outcome.registry_targeting = {
            "specialties": [str(v) for v in (targeting.get("specialties") or [])],
            "condition_keywords": [str(v) for v in (targeting.get("condition_keywords") or [])],
            "body_regions": [str(v) for v in (targeting.get("body_regions") or [])],
            # Only maintained identities from the exact offered snapshot enter
            # public diagnostics. Unknown authored text remains protected.
            "functional_targets": [],
        }
        candidates = await self._registry_candidates(assessment, target_language)
        # SPEC-ORCHESTRATOR: Call 1 named the needs; the whole registry was
        # searched per need. Empty for a legacy assessment (today's pool).
        by_need: list[dict[str, Any]] = [dict(row) for row in getattr(candidates, "by_need", None) or []]
        # TWO LEVELS OF NEED (NEED-1): each searched need keeps its ICF level
        # and the facts it answers, for the author and the closure; a need the
        # plan answers with education, diet, monitoring or referral is not an
        # exercise search and reaches the author as a care need.
        declared = {str(n["need_id"]): n for n in retrieval_needs(assessment)}
        for need in by_need:
            for key in ("need_level", "fact_ids"):
                if key in declared.get(str(need.get("need_id")), {}):
                    need[key] = declared[str(need.get("need_id"))][key]
        assessment["_care_needs"] = care_needs(assessment)
        # CON: Call 1's case-wide restrictions, each citing an accepted fact.
        from .case_restrictions import accepted_case_restrictions

        assessment["_case_restrictions"] = accepted_case_restrictions(assessment)
        retrieval_audit = getattr(candidates, "retrieval_audit", None)
        if by_need:
            outcome.registry_targeting["retrieval"] = dict(retrieval_audit or {})
            # GENERATE BROADLY, WARN PRECISELY: names only, or meaning search
            # over only part of the library, is said so (SILENT-1).
            outcome.findings.extend(retrieval_condition_findings(retrieval_audit))
            outcome.findings.extend(retrieval_identity_findings(retrieval_audit))
            outcome.findings.extend(retrieval_needs_not_searched_findings(assessment))
        else:
            outcome.findings.extend(retrieval_needs_absent_findings(assessment))
        outcome.findings.extend(assessment_fields_absent_findings(assessment))
        outcome.findings.extend(source_coverage_findings(run.case_text, assessment.get("facts") or []))
        target_observations = getattr(candidates, "functional_targeting", None) or {
            "state": "unobserved", "scope": "legacy_or_unreported_pool", "targets": []
        }
        outcome.registry_targeting["functional_target_observations"] = target_observations
        outcome.registry_targeting["functional_targets"] = list(dict.fromkeys(
            name
            for item in target_observations.get("targets", [])
            for name in item.get("canonical_names", [])
        ))
        # A ROW WITH NO REVIEWED NAME IN THE PLAN LANGUAGE IS NOT OFFERED (ledger
        # HX F§4.1 / F§4.3 / CB§8). Offered, the author could select it and
        # every later bind stopped the whole job (REGISTRY_BINDING_MISSING) over
        # one exercise's missing translation. It is kept out of the pool before
        # Call 2 and the doctor is told which rows were left out; a selected id
        # outside the pool is withheld like any unoffered one (V2-N1).
        untranslated = [
            row for row in candidates if registry_display_name(row, target_language) is None
        ]
        if untranslated:
            left_out = {str(row.exercise_id) for row in untranslated}
            candidates = [row for row in candidates if str(row.exercise_id) not in left_out]
            outcome.findings.append(
                {
                    "kind": "registry_rows_untranslated",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(left_out)} matching registry exercise(s) have no reviewed name in "
                        f"{target_language} and were not offered to the plan: {sorted(left_out)[:6]}"
                    ),
                    "paths": sorted(left_out),
                    "subjects": {
                        str(row.exercise_id): {
                            "text": str(row.canonical_name or row.exercise_id)[:SUBJECT_MAX_CHARS],
                            "source": "registry",
                        }
                        for row in untranslated
                    },
                }
            )
        if by_need:
            # A need offers only rows that are still in the pool (translated).
            offered_now = {str(row.exercise_id) for row in candidates}
            for need in by_need:
                need["candidates"] = [
                    c for c in need.get("candidates") or [] if str(c.get("exercise_id")) in offered_now
                ]
            # The verifier judges each registry exercise against the need it names.
            assessment["_registry_needs"] = [
                {key: need[key] for key in ("need_id", "query", "parent_need_id", "component_id", "restrictions", "origin_ids", "need_level", "fact_ids") if key in need}
                for need in by_need
            ]
        outcome.segment_seconds["registry_retrieval"] = round(
            time.monotonic() - registry_started, 3
        )
        outcome.registry_offered = len(candidates)
        outcome.registry_pool_ids = [
            str(getattr(row, "exercise_id", "") or "") for row in candidates
        ]
        signal = dataclasses_replace(signal, registry_coverage=len(candidates))
        run.by_need = by_need
        run.candidates = candidates
        run.signal = signal
        return None

    async def _skip_external_evidence_single_request(self, run: _RunState) -> bool:
        """single_llm: the request was answered without literature; none is fetched after it.

        The questions the assessment names stay disclosed as unanswered evidence
        gaps (REQUIRED_EVIDENCE_NOT_SEARCHED is the three_stage word for a cap;
        here the arm itself is the cause and says so). The verifier judges every
        claim against what was supplied; a claim needing literature is withheld.
        """
        from .generation_strategy import SINGLE_LLM
        if getattr(run, "strategy", None) != SINGLE_LLM:
            return False
        planned = [q for q in list((run.assessment or {}).get("evidence_queries") or []) if isinstance(q, dict)]
        run.planned, run.capped, run.safety_searched, run.pack = [], [], set(), []
        run.medication_label_requests = []
        if planned:
            run.outcome.findings.append({
                "kind": "evidence_not_retrieved_single_request",
                "outcome": "DOCTOR_ATTENTION",
                "detail": (f"{len(planned)} evidence question(s) the single-request reading named were not "
                           "searched: the single_llm experiment retrieves no literature after its one "
                           "request. No plan content is presented as supported by literature."),
                "paths": [str(q.get("query_id") or f"evidence_queries.{i}") for i, q in enumerate(planned)],
                "subjects": {
                    str(q.get("query_id") or f"evidence_queries.{i}"): {
                        "text": " — ".join(
                            str(q.get(key) or "").strip()
                            for key in ("intervention", "condition")
                            if str(q.get(key) or "").strip()
                        )[:SUBJECT_MAX_CHARS],
                        "source": "evidence",
                    }
                    for i, q in enumerate(planned)
                },
            })
        return True

    async def _plan_evidence_searches(self, run: _RunState) -> CandidateOutcome | None:
        if await self._skip_external_evidence_single_request(run):
            return None
        """Which of layer 1's evidence questions are searched: safety domains, need routing, the cap; each gap disclosed."""
        assessment = run.assessment
        outcome = run.outcome
        structured_assessment = run.structured_assessment
        # An empty, successfully read catalogue is a supported external-fallback
        # case. Retrieval and independent verification still govern authored
        # exercises. A registry read failure remains a technical failure above.

        # ── retrieval: the server executes what the model planned ─────────
        # THE EVIDENCE QUESTIONS CAME WITH LAYER 1. There is no second call to
        # plan them and no term table to compile them from: naming the
        # literature a set of facts requires is the same reading that produced
        # the facts. A case whose questions are inadequate is a case layer 1
        # answered badly, and that is a HOLD, not another reasoning stage.
        planned = list(assessment.get("evidence_queries") or [])
        # Candidate identity is not clinical adequacy. Until Author judges the
        # actual records, every exercise need's conditional external exercise
        # question is executed under the normal provenance checks, cap and
        # deadline: Assess's own when it wrote one, otherwise the one written
        # from Assess's own need query and condition (EXT, staging hip
        # 092c21f0: chair_transfer closed NO_INTERNAL_FIT after 0 searches).
        # Never composed from a registry score; no LLM call.
        derived, outcome.registry_targeting["conditional_evidence"] = conditional_exercise_questions(
            planned, run.by_need
        )
        planned.extend(derived)
        # SAFETY DOMAINS (B2B item 1, owner spec 2026-10-04): every domain
        # Call 1 marks relevant is searched through its one question, whatever
        # its status or need state; coverage gaps are Doctor Attention
        # findings. Registry exercises never reach this list.
        from .safety_domains import plan_safety_domains

        safety_searched, safety_findings, outcome.safety_domain_audit = plan_safety_domains(
            assessment, planned
        )
        outcome.findings.extend(safety_findings)
        assessment["_safety_domain_audit"] = list(outcome.safety_domain_audit)
        # EVERY CURRENT MEDICINE OF THE RECORD REACHES THE LABEL QUESTIONS (R1h,
        # staging hip 092c21f0: 6 of 13 named). Each fact's own names are added
        # to the interaction and precaution questions; a medicine that cannot
        # reach a label is named to the doctor (case_medicines).
        from .case_medicines import complete_label_questions

        planned, run.medication_label_requests, label_request_findings = complete_label_questions(
            planned, safety_searched, assessment
        )
        outcome.findings.extend(label_request_findings)
        not_searched = {
            query_id
            for row in outcome.safety_domain_audit
            for query_id in row.get("not_searched_query_ids") or []
        }
        planned = [q for q in planned if str(q.get("query_id") or "") not in not_searched]
        if self._execution.explicit_need_states:
            from .evidence_need_routing import route_needs
            try:
                planned, outcome.evidence_need_routing, disclosures = route_needs(
                    planned, always_search=frozenset(safety_searched), drop_invalid=True,
                    needs=assessment.get("retrieval_needs") or [],
                )
            except (ValueError, TypeError, AttributeError):
                # NEVER-FAIL d8 (B2B): an unreadable routing is not searched,
                # and the run goes on without it, disclosed.
                from .partial_delivery import routing_invalid_finding

                outcome.findings.append(routing_invalid_finding(
                    [str((q or {}).get("query_id") or "") for q in planned if isinstance(q, dict)],
                    "the evidence-need routing could not be read",
                ))
                planned, outcome.evidence_need_routing, disclosures = [], [], []
            # A conditional exercise question serves one exercise need (EXT):
            # when that need is served by a delivered exercise, its conditional
            # evidence is not an open intake requirement (see _sign_artifact).
            conditional = {
                str(r.get("query_id")): str(r.get("need_id"))
                for r in outcome.registry_targeting.get("conditional_evidence") or [] if r.get("query_id")
            }
            for record in outcome.evidence_need_routing:
                need_of = conditional.get(str(record.get("assessor_query_id") or record.get("query_id") or ""))
                if need_of:
                    record["conditional_need_id"] = need_of
            invalid = [r["query_id"] for r in outcome.evidence_need_routing if r.get("invalid")]
            if invalid:
                from .partial_delivery import routing_invalid_finding

                outcome.findings.append(routing_invalid_finding(
                    invalid, "each lacks an identity or a valid need state"
                ))
            assessment.setdefault("_required_context_disclosures", []).extend(disclosures)
        if self._execution.minimum_evidence:
            supplementary = [
                q for q in planned
                if q.get("status") != "REQUIRED" and str(q.get("query_id") or "") not in safety_searched
            ]
            planned = [
                q for q in planned
                if q.get("status") == "REQUIRED" or str(q.get("query_id") or "") in safety_searched
            ]
            if supplementary:
                outcome.findings.append({
                    "kind": "supplementary_searches_not_requested", "outcome": "PROCEED",
                    "detail": "Policy limits retrieval to the assessment's required knowledge gaps.",
                    "paths": [str(q.get("query_id") or "") for q in supplementary],
                    "subjects": {
                        str(q.get("query_id") or ""): {
                            "text": " — ".join(
                                str(q.get(key) or "").strip()
                                for key in ("intervention", "condition")
                                if str(q.get(key) or "").strip()
                            )[:SUBJECT_MAX_CHARS],
                            "source": "evidence",
                        }
                        for q in supplementary
                        if str(q.get("condition") or q.get("intervention") or "").strip()
                    },
                })
        decision: RoutingDecision = route(assessment=structured_assessment)
        outcome.routing_reasons = dict(decision.reasons)
        if not planned and not self._execution.minimum_evidence:
            # NEVER-FAIL d8 (B2B): no question is a disclosed gap, not a stop;
            # the plan is written with no literature pack and verified as usual.
            from .partial_delivery import questions_absent_finding

            outcome.findings.append(questions_absent_finding())

        # A question ID is a coverage/provenance key, not a clinical label.
        # Distinct searches sharing one ID cannot produce an auditable receipt.
        # Reject that malformed assessment before buying any evidence search.
        # NEVER-FAIL d8 (B2B): such a question is not searched (its receipt
        # would be unauditable); every other question still is, disclosed.
        question_keys: dict[str, tuple[Any, ...]] = {}
        unidentifiable: list[str] = []
        identified: list[dict[str, Any]] = []
        for query in planned:
            identifier = str(query.get("query_id") or "").strip()
            key = retrieval_group_key(query)
            if not identifier or (identifier in question_keys and question_keys[identifier] != key):
                unidentifiable.append(identifier)
                continue
            question_keys[identifier] = key
            identified.append(query)
        if unidentifiable:
            from .partial_delivery import routing_invalid_finding

            outcome.findings.append(routing_invalid_finding(
                unidentifiable, "an identifier is missing or names a different question"
            ))
            planned = identified

        # AT MOST N DISTINCT SEARCHES (A-CALL-4). Required questions first, in the
        # order layer 1 wrote them; what does not fit is disclosed, never silent.
        # The cap (PLAN_V3_MAX_EVIDENCE_QUERIES, 8) bounds the ordinary
        # questions; the one question per relevant safety domain (at most 11)
        # is searched beside them (B2B, measured: ~0.4 s per PubMed dispatch,
        # 0.05-1.7 s per question on the live v2 runs of 2026-10-04, at
        # concurrency 3 inside the 60 s evidence window). An exercise need the
        # registry cannot serve is searched beside them too (P3, owner
        # 2026-10-11: external retrieval is core, never optional fallback): its
        # one conditional question is never capped, only bounded by the deadline.
        conditional_ids = {
            str(r.get("query_id") or "")
            for r in outcome.registry_targeting.get("conditional_evidence") or [] if r.get("query_id")
        }
        beside = [q for q in planned
                  if str(q.get("query_id") or "") in safety_searched or str(q.get("query_id") or "") in conditional_ids]
        ordinary = [q for q in planned if not any(q is b for b in beside)]
        ordinary, capped = cap_evidence_queries(ordinary, self._max_evidence_queries)
        kept_ids = {id(q) for q in [*ordinary, *beside]}
        planned = [q for q in planned if id(q) in kept_ids]
        # The publication filter per question type (SPEC-SOURCES): lifted only
        # for the searched adverse-event / interaction / medication-precaution
        # questions; recorded on every search's audit row.
        from .safety_domains import publication_scope_for

        planned = [
            {**q, "publication_scope": publication_scope_for(q, safety_searched),
             "safety_domain": safety_searched[str(q.get("query_id") or "")]}
            if str(q.get("query_id") or "") in safety_searched
            else q
            for q in planned
        ]
        if capped:
            outcome.findings.append(
                {
                    "kind": "evidence_queries_capped",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(capped)} evidence question(s) beyond the cap of "
                        f"{self._max_evidence_queries} distinct searches were not run"
                    ),
                    "paths": [str(q.get("query_id") or "") for q in capped],
                    # A search is named by what it looked for; PubMed queries are English.
                    "subjects": {
                        str(q.get("query_id") or ""): {
                            "text": " — ".join(
                                str(q.get(key) or "").strip()
                                for key in ("intervention", "condition")
                                if str(q.get(key) or "").strip()
                            )[:SUBJECT_MAX_CHARS],
                            "source": "evidence",
                        }
                        for q in capped
                        if str(q.get("condition") or q.get("intervention") or "").strip()
                    },
                    # A REQUIRED question can fall past the cap under PROCEED;
                    # the count makes that visible without reading every path.
                    "required_dropped": sum(
                        1 for q in capped if str((q or {}).get("status")) == "REQUIRED"
                    ),
                }
            )
        run.capped = capped
        run.planned = planned
        run.safety_searched = safety_searched
        # EXT: `planned` records whether the need's conditional question is
        # among the searches this run executes (after routing and the cap).
        searched_ids = {str(q.get("query_id") or "") for q in planned}
        for record in outcome.registry_targeting.get("conditional_evidence") or []:
            record["planned"] = bool(record.get("query_id")) and record["query_id"] in searched_ids
        return None

    def _source_permission_refused(
        self, outcome: CandidateOutcome, refused: BaseException, started: float, *, job_id: Any = None
    ) -> CandidateOutcome:
        """A run-wide source grant refusal: decided now, alerted, delivered as a draft."""
        from .operator_alert import operator_alert
        from .technical_failure import permission_diagnostic

        diagnostic = permission_diagnostic(refused) or {}
        outcome.technical_failure = technical_failure_summary(refused)
        outcome.technical_failure["permission"] = diagnostic
        operator_alert(
            "SOURCE_PERMISSION_REFUSED",
            job_id=str(job_id) if job_id else None,
            dataset=str(diagnostic.get("source") or "-"),
            refused_at=str(diagnostic.get("refused_at") or "-"),
            reasons=tuple(diagnostic.get("reasons") or ()),
        )
        return self._stop(
            outcome,
            fp.decide(
                fp.FailureKind.SOURCE_PERMISSION_REFUSED,
                "A source's reviewed grant refused a use this run requires; operator repair is required.",
            ),
            started,
        )

    async def _retrieve_evidence(self, run: _RunState) -> CandidateOutcome | None:
        from .generation_strategy import SINGLE_LLM
        if getattr(run, "strategy", None) == SINGLE_LLM:
            run.pack = []
            return None
        """Run the planned searches inside one window; every unanswered required question is disclosed."""
        capped = run.capped
        outcome = run.outcome
        planned = run.planned
        report = run.report
        safety_searched = run.safety_searched
        started = run.started
        # Retrieval is server work between two layers, and it is not instant.
        # Naming it keeps the screen moving through a window that would
        # otherwise look like the assessment had stalled.
        await report("retrieve_evidence")
        retrieval_started = time.monotonic()
        # All batches, semaphore waits and source retries share one window.
        # Deduplicate for instrumentation; batches cannot extend the deadline.
        distinct_queries = len({retrieval_group_key(q) for q in planned if isinstance(q, dict)})
        batches = max(
            1, (distinct_queries + self._RETRIEVAL_CONCURRENCY - 1) // self._RETRIEVAL_CONCURRENCY
        )
        from app.features.plan_generation.application.dispatch_budget import evidence_time_budget
        retrieval_deadline_s = evidence_time_budget(
            configured=self._evidence_deadline_s, batches=batches,
            remaining=generation_seconds_remaining(self._generation_deadline),
        )
        if retrieval_deadline_s <= 0 and await self._retrieval_replays(planned):
            # A REPLAY NEEDS NO WINDOW. Every question was answered on an earlier
            # attempt and is read back from the checkpoint; no source is
            # contacted, so the remaining time decides nothing here. The calls
            # after it are gated where they dispatch (bind_to_generation_deadline).
            retrieval_deadline_s = float(self._evidence_deadline_s)
        if retrieval_deadline_s <= 0:
            # NO WINDOW IS NOT AN OUTAGE. What remains of the generation cannot
            # fund the author and verifier calls, so no source is contacted; a
            # 0-second timer used to expire here and blame the source
            # (EVIDENCE_SOURCE_UNREACHABLE) for a search that never ran.
            from app.features.plan_generation.application.dispatch_budget import GenerationDeadlineReached

            outcome.technical_failure = technical_failure_summary(GenerationDeadlineReached(
                "evidence retrieval: the remaining generation time cannot fund the author and "
                "verifier calls; no evidence source was contacted."
            ))
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.LLM_TIMEOUT,
                    "The generation deadline left no time for evidence retrieval; no source was contacted.",
                ),
                started,
            )
        timed_out_ids: list[str] = []
        try:
            # REQUIRED RETRIEVAL HAS A FINITE BATCH-COUNT DEADLINE (A-CALL-4).
            # Read adapters also enforce the remaining worker lease. A source's
            # own TimeoutError is still re-raised, as `read_within_lease` does.
            #
            # THE WINDOW KEEPS WHAT IT ANSWERED (ledger audit-7 §35 / F6). One
            # asyncio.timeout over every question discarded the questions that
            # had already answered and stopped the job when the slowest one
            # (NCBI retries: 3 x 25 s per request) ran past it. `_retrieve` now
            # owns the window: searches still running at its end are cancelled
            # (no attempt outlives it), every answered question is kept, and the
            # unanswered ones are disclosed below as gaps; the job goes on.
            pack = await self._retrieve(planned, deadline_s=retrieval_deadline_s)
            timed_out_ids = list(getattr(self, "_retrieval_timed_out", []) or [])
        except (EvidenceSourceUnreachable, CandidateJobBudgetBoundary) as exc:
            outcome.technical_failure = technical_failure_summary(exc)
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.JOB_BUDGET_BOUNDARY
                    if getattr(exc, "code", None) == "CANDIDATE_JOB_BUDGET_BOUNDARY"
                    else fp.FailureKind.EVIDENCE_SOURCE_UNREACHABLE,
                    "Read-only evidence retrieval paused at the worker lease boundary."
                    if isinstance(exc, CandidateJobBudgetBoundary)
                    else "The configured evidence sources could not be reached.",
                ),
                started,
            )
        finally:
            # Empty and failed searches are part of the same audit as hits.
            outcome.evidence_query_audit = [
                *list(getattr(self._evidence, "query_audit", []) or []),
                *list(getattr(self, "_evidence_pack_audit", []) or []),
            ]
            outcome.segment_seconds["evidence_retrieval"] = round(
                time.monotonic() - retrieval_started, 3
            )
        outcome.evidence_retrievals = len(planned)
        outcome.evidence_pack_size = len(pack)
        # A SOURCE NOT CHECKED AGAINST CURRENT PUBMED IS DISCLOSED, WHATEVER THE
        # POLICY SAYS (ledger EV-1). This was gated on the bundle's
        # `unknown_status == "disclose"`, and the staging bundle carries {}: no
        # doctor was ever told. Fail closed: only a source the retriever stamped
        # `pubmed_current` (current PubMed publication types read for it) counts
        # as checked.
        # A regulatory label has no retraction status; its currency is its
        # version, cited in its id (SPEC-SOURCES).
        unchecked = sorted(
            {
                str(item.pmid) for item in pack
                if str(item.retraction_status or "") not in {"pubmed_current", "label_version"}
            }
        )
        if unchecked:
            outcome.findings.append({
                "kind": "evidence_retraction_status_limited", "outcome": "PROCEED",
                "detail": (
                    f"{len(unchecked)} of {len(pack)} source(s) were not checked against current PubMed "
                    "publication types (retraction); their current status is not certified: "
                    f"{unchecked[:6]}"
                ),
                "paths": unchecked,
                "subjects": {
                    str(item.pmid): {"text": str(item.title or item.pmid)[:SUBJECT_MAX_CHARS], "source": "evidence"}
                    for item in pack
                    if str(item.pmid) in set(unchecked)
                },
            })

        # A REGULATORY LABEL THAT WAS NOT READ IS SAID SO (SILENT-3): a failed
        # lookup or a drug beyond the per-question bound left only an audit row.
        from .safety_domains import label_coverage_findings, label_evidence_coverage, label_lookup_findings

        outcome.findings.extend(label_lookup_findings(outcome.evidence_query_audit))
        outcome.findings.extend(label_coverage_findings(label_evidence_coverage(outcome.evidence_query_audit, pack)))

        # AN EXTERNAL SOURCE THAT COULD NOT BE READ IS AN EXPLICIT GAP, AND THE
        # PLAN IS STILL GENERATED (owner order 2026-10-09; staging 05d9d0e9 was
        # held, waited out and drafted with no plan over one refused openFDA
        # lookup). Every gap - domain, source, reason, affected items - is
        # recorded on the artifact, given to Calls 2 and 3 so nothing is
        # presented as resting on evidence that was not read, and is a Doctor
        # Attention finding the doctor must decide on before approval. A
        # timed-out question keeps its deadline finding below as its decision.
        from .evidence_gaps import (
            TIMEOUT,
            alert_operator,
            evidence_gaps,
            gap_findings,
            gap_query_ids,
            model_view,
        )

        gaps = evidence_gaps(
            outcome.evidence_query_audit, planned=[*planned, *capped], timed_out_ids=timed_out_ids
        )
        outcome.evidence_gaps = gaps
        outcome.findings.extend(gap_findings([g for g in gaps if g["reason"] != TIMEOUT]))
        if gaps:
            run.assessment["_evidence_gaps"] = model_view(gaps)
            try:
                alert_operator(gaps, job_id=(run.subject or {}).get("job_id"))
            except Exception:  # noqa: BLE001 - an alert line never stops a generation
                logger.warning("evidence_gap_operator_alert_failed", exc_info=True)
        source_gap_ids = gap_query_ids(gaps)

        # GENERATE BROADLY, WARN PRECISELY (EV-4, C1-1). A required question
        # with no usable source is an evidence GAP the doctor must decide on,
        # never a reason to discard the case: staging jobs aa715cc2 and
        # df81cf0a stopped after Call 1 although their other required
        # questions had 13 and 8 articles. The author still writes from what
        # IS supported (registry, patient facts, the other questions' sources);
        # Call 3 independently verifies every claim and withholds anything
        # unsupported, so nothing unsupported is presented as supported. The
        # gap is disclosed per question and is an approval prerequisite
        # (`requires_verification_findings_review`, below). No text is written
        # to fill it.
        #
        # Two different facts, two findings. A question the search cap left
        # unasked was never searched; "no retrieved source" would be false for
        # it (C1-1). A question that was searched has no source that passed
        # retrieval and screening; that wording holds whether the source
        # answered nothing or answered and the relevance screen removed every
        # article (df81cf0a: 10 retrieved, 0 kept).
        required = [
            q for q in [*planned, *capped]
            if str((q or {}).get("status")) == "REQUIRED"
            or str((q or {}).get("query_id") or "") in safety_searched
        ]
        covered_ids = {query_id for article in pack for query_id in article.query_ids}
        capped_ids = {str((q or {}).get("query_id") or "") for q in capped}
        # A question whose source could not be read was not "searched with no
        # source passing screening": it is its gap's, disclosed above.
        missing_ids = list(dict.fromkeys(
            str(q.get("query_id") or "") for q in required
            if str(q.get("query_id") or "") not in covered_ids
            and str(q.get("query_id") or "") not in source_gap_ids
        ))

        def _gap_subjects(ids: list[str]) -> dict[str, dict[str, str]]:
            return {
                str(q.get("query_id") or ""): {
                    "text": " — ".join(
                        str(q.get(key) or "").strip()
                        for key in ("intervention", "condition")
                        if str(q.get(key) or "").strip()
                    )[:SUBJECT_MAX_CHARS],
                    "source": "evidence",
                }
                for q in required if str(q.get("query_id") or "") in ids
            }

        late_ids = set(timed_out_ids)
        unanswered = [i for i in missing_ids if i not in capped_ids and i not in late_ids]
        unasked = [i for i in missing_ids if i in capped_ids]
        if timed_out_ids:
            late_required = [i for i in missing_ids if i in late_ids]
            late_other = [i for i in timed_out_ids if i not in set(late_required)]
            if late_required:
                outcome.findings.append({
                    "kind": REQUIRED_EVIDENCE_DEADLINE_REACHED,
                    "outcome": "DOCTOR_ATTENTION",
                    "detail": (
                        f"{len(late_required)} required evidence question(s) did not finish inside "
                        f"the {retrieval_deadline_s:g} s evidence window and were not answered; the "
                        "other questions' sources were kept. No plan content is presented as "
                        "supported by evidence for them; Doctor decision is required before approval."
                    ),
                    "paths": late_required,
                    "subjects": _gap_subjects(late_required),
                })
            if late_other:
                outcome.findings.append({
                    "kind": "evidence_deadline_reached",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(late_other)} evidence question(s) did not finish inside the "
                        f"{retrieval_deadline_s:g} s evidence window and were not answered."
                    ),
                    "paths": late_other,
                    "subjects": {
                        str(q.get("query_id") or ""): {
                            "text": " — ".join(
                                str(q.get(key) or "").strip()
                                for key in ("intervention", "condition")
                                if str(q.get(key) or "").strip()
                            )[:SUBJECT_MAX_CHARS],
                            "source": "evidence",
                        }
                        for q in planned
                        if str(q.get("query_id") or "") in set(late_other)
                        and str(q.get("condition") or q.get("intervention") or "").strip()
                    },
                })
        if unanswered:
            outcome.findings.append({
                "kind": REQUIRED_EVIDENCE_COVERAGE_GAP,
                "outcome": "DOCTOR_ATTENTION",
                "detail": (
                    f"{len(unanswered)} required evidence question(s) were searched and no "
                    "source passed retrieval and relevance screening. No plan content is "
                    "presented as supported by evidence for them; Doctor decision is required "
                    "before approval."
                ),
                "paths": unanswered,
                "subjects": _gap_subjects(unanswered),
            })
        if unasked:
            outcome.findings.append({
                "kind": REQUIRED_EVIDENCE_NOT_SEARCHED,
                "outcome": "DOCTOR_ATTENTION",
                "detail": (
                    f"{len(unasked)} required evidence question(s) were not searched because "
                    f"of the cap of {self._max_evidence_queries} distinct searches. Doctor "
                    "decision is required before approval."
                ),
                "paths": unasked,
                "subjects": _gap_subjects(unasked),
            })
        run.pack = pack
        return None

    async def _author_plan(self, run: _RunState) -> CandidateOutcome | None:
        """Layer 2: author the plan; an abstention stops, a wrong language label is disclosed."""
        assessment = run.assessment
        by_need = run.by_need
        candidates = run.candidates
        original_sources = run.original_sources
        outcome = run.outcome
        pack = run.pack
        report = run.report
        signal = run.signal
        started = run.started
        target_language = run.target_language
        # ── LAYER 2: AUTHOR ───────────────────────────────────────────────
        author_schema = (
            author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, by_need) if by_need else GROUNDED_REHAB_PLAN_SCHEMA
        )
        from .generation_strategy import SINGLE_LLM
        if getattr(run, "strategy", None) == SINGLE_LLM:
            # The one request already answered (_author_single_request): its plan
            # part is accepted here exactly as a dispatched AUTHOR answer.
            authored, call, author_checked = run.single_author, run.single_call, bool(run.single_checked)
        else:
            await report(LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value)
            authored, call, author_checked = await self._author(
                assessment=assessment,
                pack=pack,
                candidates=candidates,
                target_language=target_language,
                signal=signal,
                original_sources=original_sources,
                by_need=by_need,
                tool_schema=author_schema,
                presentation_texts=outcome.presentation_master,
                budget_language=run.budget_language,
            )
            outcome.calls.append(call)
            outcome.logical_stages += (LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value,)
        # The four-language texts are the presentations' input, not plan
        # content: taken off the answer before it is graded or stored.
        # THE ONE SPLIT (owner, 2026-10-12): each presented plan text arrives as
        # {en, ru, uz, uz_cyrl}; the English plan goes on exactly as before and
        # every leaf gives one pair, so author coverage is complete by
        # construction. A legacy answer's presentation_texts list is read once.
        if isinstance(authored, dict) and (outcome.presentation_master or "presentation_texts" in authored):
            from .llm_functions import split_four_language_answer
            from .plan_presentations import presentation_text_pairs

            authored, rows = split_four_language_answer(authored)
            outcome.presentation_texts = presentation_text_pairs(rows, (authored.get("plan") or {}).get("untranslated_terms") or ())
        # ID MEMBERSHIP IS CHECKED PER CLAIM HERE, NOT OVER THE WHOLE PAYLOAD.
        #
        # At the assessment, an invented source id poisons the facts and the
        # whole answer is refused. At authoring it must not: one bad citation
        # among a hundred good claims is a claim to WITHHOLD, and refusing the
        # artifact whole is the incumbent failure mode this design exists to
        # remove — a complete plan destroyed over one line. `_admit_statements`
        # below drops exactly the offending claims and the artifact discloses
        # them; if nothing survives, the run holds.
        # The recovery wrapper already validated this answer against the bound
        # wire schema, which narrows this one: not checked again (HX F-G14).
        failure = fp.assess_model_output(
            payload=authored,
            schema=None if author_checked else (
                author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, by_need, bound=False)
                if by_need else GROUNDED_REHAB_PLAN_SCHEMA
            ),
        )
        if failure is not None:
            return self._stop(outcome, failure, started)
        unresolved: list[tuple[str, str]] = []
        statements = canonicalise_claim_paths(materialize_author_statement_references(
            list(authored.get("statements") or []), authored.get("plan"), refused=unresolved
        ))
        # A null-text statement whose path holds no plan value is withheld on
        # its own, like an invented citation; the rest of the plan goes on.
        for path, reason in unresolved:
            outcome.withheld_reasons.setdefault(path, f"admission:STATEMENT_REFERENCE_UNRESOLVED:{reason}")
        # The delivered plan's action labels are the server's, not the
        # author's (HX B-09 / L-17): the web client renders its own.
        authored["plan"]["actions"] = dict(SERVER_PLAN_ACTIONS)
        # A registry exercise's name is the registry's (HX D-08): the author
        # leaves it empty and the server names it before the body is graded.
        name_registry_exercises(
            authored["plan"], {row.exercise_id: row for row in candidates}, target_language
        )
        # V5, 4.1: every plan row (exercise, phase, medicine, alert, interaction,
        # diet row, ...) gets its stable identity before any check names a row,
        # so pruning never re-points a finding (domain/plan_rows).
        from app.features.plan_generation.domain.phase_continuity import link_continuations
        from app.features.plan_generation.domain.plan_rows import stamp_rows

        stamp_rows(authored["plan"])
        # 4.4: the same exercise in a later phase is a continuation of its earlier
        # occurrence (domain/phase_continuity), never an unrelated card.
        link_continuations(authored["plan"])

        # THE LANGUAGE WAS REQUESTED, NOT NEGOTIATED.
        #
        # The artifact took `authored.get("target_language") or target_language`,
        # so an author that answered in the wrong language had the artifact
        # relabelled to match its answer instead of being refused. A Russian
        # patient would have received an English plan carrying the word
        # "English" — correctly labelled and useless. A mismatch is a language
        # error, and the verifier has a verdict for exactly that.
        # AN AUTHOR THAT DECLINED IS A STOP, NOT AN EMPTY ACTIONABLE PLAN. The
        # delivered schema lets layer 2 abstain (contraindicated, insufficient
        # information, evidence unavailable); the runner then validated the
        # body, silently dropped its phases and marked it actionable (Codex
        # finding 10). The abstention is the outcome: a clinical hold, or a
        # technical failure when it is for want of evidence (C4).
        authored_verdict = str((authored.get("plan") or {}).get("verdict") or "").lower()
        if authored_verdict in ABSTAINING_PLAN_VERDICTS:
            reason = str((authored.get("plan") or {}).get("abstention_reason") or "")
            if outcome.assessment_presentation is not None:
                outcome.assessment_presentation["disposition_reason"] = reason
                outcome.assessment_presentation["reason_source"] = "author_abstention"
            # "NO EVIDENCE" IS A FACT ONLY OVER AN EMPTY PACK (OM-54). There the
            # server itself holds no usable source: an evidence outage of this
            # job, told as such (C4), and a retry replays the same frozen
            # searches, so it is as final as the zero-hit stop above. Over a
            # non-empty pack the sources passed screening and were in the
            # author's hands: `evidence_unavailable` is then the author's own
            # judgement of them, a clinical abstention like contraindicated and
            # insufficient information, and the doctor reads the author's reason
            # as the question - never "no source passed screening".
            kind = (
                fp.FailureKind.EVIDENCE_UNAVAILABLE
                if authored_verdict == "evidence_unavailable" and not pack
                else fp.FailureKind.AUTHOR_ABSTAINED
            )
            if kind is fp.FailureKind.EVIDENCE_UNAVAILABLE:
                outcome.technical_failure = self._evidence_not_found(outcome)
            return self._stop(
                outcome,
                fp.decide(kind, f"layer 2 abstained ({authored_verdict}): {reason[:200]}"),
                started,
            )

        declared = str(authored.get("target_language") or "")
        if declared and declared != target_language:
            # A LABEL IS ONE FIELD. The plan's own words decide, leaf by leaf,
            # below (A-CLIN-4); a wrong tag on a plan written in the right script
            # used to fail the whole generation.
            outcome.findings.append(
                {
                    "kind": "declared_language_mismatch",
                    "outcome": "PROCEED",
                    "detail": f"the author declared {declared!r}; the plan language is {target_language!r}",
                }
            )
        run.authored = authored
        run.call = call
        run.statements = statements
        return None

    async def _grade_authored_body(self, run: _RunState) -> CandidateOutcome | None:
        """Derive the timeline and grade the authored body against the domain contract before layer 3 is bought."""
        assessment = run.assessment
        authored = run.authored
        outcome = run.outcome
        report = run.report
        started = run.started
        statements = run.statements
        await report("validate_prescriptions")
        unlocalized: list[str] = []
        try:
            localized_claims = disclosure_claims(assessment, {**authored, "statements": statements},
                                                 unlocalized=unlocalized)
            # A required disclosure the answer did not localize is withheld on its
            # own and delivered as the server's source sentence for the doctor
            # (disclosures_for_delivery), never a stop of the run.
            for path in unlocalized:
                outcome.withheld_reasons.setdefault(path, "admission:DISCLOSURE_NOT_LOCALIZED")
                if path not in outcome.withheld_paths:
                    outcome.withheld_paths.append(path)
        except ValueError as exc:
            return self._stop(
                outcome, fp.decide(fp.FailureKind.MISSING_REQUIRED_FIELDS, str(exc)), started
            )
        # THE CALENDAR FOLLOWS THE ONE GROUNDED CLAIM. Day counts are derived
        # from `plan_metadata.total_duration_weeks` before anything reads them:
        # the verifier sees the derived numbers as structure, the schedule is
        # built from them, and the author is never asked to restate them.
        authored["plan"], outcome.timeline = derive_timeline(authored.get("plan"))
        derived_timeline_inputs = timeline_inputs(authored.get("plan"))
        problems = validate_plan_body(authored.get("plan"))
        if problems:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    f"the authored plan is not usable: {problems[:6]}",
                ),
                started,
            )
        # THE ENTITY GRADES THE BODY HERE, NOT AFTER LAYER 3. The wire schema
        # binds the provider; GeneratedPlan is what the server, the API and the
        # doctor screen read. Staging job 3df322e9 (2026-09-06) reached PROCEED
        # and then failed `GeneratedPlan.model_validate` in the runner - a
        # non-ISO start_date the wire schema allowed - so a paid verification
        # ended as UNEXPECTED_ERROR. The two schemas are now held equal by
        # tests/unit/test_author_schema_is_as_strict_as_the_domain.py; this
        # names any residual mismatch as a typed failure before layer 3 is
        # bought, with the offending fields.
        try:
            GeneratedPlan.model_validate(authored.get("plan"))
        except PydanticValidationError as exc:
            where = [
                ".".join(str(part) for part in error.get("loc", ()))
                + ": "
                + str(error.get("msg", ""))[:80]
                for error in exc.errors()[:6]
            ]
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    f"the authored plan does not satisfy the domain contract: {where}",
                ),
                started,
            )

        # AN ARTIFACT THAT SAYS NOTHING IS NOT A VERIFIED ARTIFACT.
        #
        # An empty statement list made every downstream check agree by silence:
        # the schema check passes (it inspects top-level keys), the verifier is
        # never called (there is nothing to batch), the omission check finds no
        # omission, and the run returned PROCEED with a policy-stamped artifact.
        # A model that produced nothing was indistinguishable from a verified
        # plan. Absence of content is a technical failure, never permission.
        if not statements or not (authored.get("plan") or {}):
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    "the author returned no plan content to verify",
                ),
                started,
            )
        run.derived_timeline_inputs = derived_timeline_inputs
        run.localized_claims = localized_claims
        return None

    async def _hold_exercises_to_their_offer(self, run: _RunState) -> CandidateOutcome | None:
        """Registry first, then external: an exercise is delivered only under the identity and need it was offered for."""
        assessment = run.assessment
        authored = run.authored
        by_need = run.by_need
        candidates = run.candidates
        outcome = run.outcome
        pack = run.pack
        signal = run.signal
        source_ids = run.source_ids
        started = run.started
        statements = run.statements
        target_language = run.target_language
        # ── REGISTRY FIRST, THEN EXTERNAL (SPEC-ORCHESTRATOR) ─────────────
        # Call 2 decided per need. A REGISTRY decision is checked against the
        # need's own candidates; gap queries are rechecked internally before
        # external discovery. Author already consumed the preplanned evidence;
        # no continuation is admitted. No identity match
        # or incomplete search alone establishes clinical fit or absence.
        need_decisions: dict[str, dict[str, Any]] = {}
        gaps = []
        if by_need:
            need_decisions, gaps, problems = validate_need_decisions(authored.get("need_decisions"), by_need)
            outcome.registry_targeting["need_decisions"] = [
                {"need_id": row["need_id"], "decision": row["decision"], "registry_id": row["registry_id"]}
                for row in need_decisions.values()
            ]
            if problems:
                outcome.registry_targeting["need_decision_problems"] = [dict(row) for row in problems]
                invalid = list(problems)
                if invalid:
                    outcome.findings.append({
                        "kind": REGISTRY_NEED_DECISION_INVALID,
                        "outcome": "DOCTOR_ATTENTION",
                        "detail": (
                            f"{len(invalid)} library need decision(s) were missing or invalid: "
                            + ", ".join(f"{row['need_id']}:{row['problem']}" for row in invalid[:6])
                        ),
                        "paths": [f"need_decisions.{row['need_id']}" for row in invalid],
                        "subjects": self._need_subjects(by_need, [row["need_id"] for row in invalid]),
                    })
            if gaps:
                from app.features.plan_generation.application.pipeline.registry_refinement import refine_registry_gaps
                refined, refinement_receipts, blocked = await refine_registry_gaps(
                    repo=self._exercises, gaps=gaps, by_need=by_need, candidates=candidates,
                    language=target_language, initial_audit=outcome.registry_targeting.get('retrieval') or {},
                    deadline=self._generation_deadline, known_identifiers=run.known_identifiers,
                    top_k=int(getattr(self, '_retrieval_top_k', 5)),
                    condition_keywords=registry_condition_keys(assessment),
                )
                outcome.registry_targeting['internal_refinement'] = refinement_receipts
                self._withhold_gaps(outcome, [{'need_id': nid, 'reason': reason} for nid, reason in blocked.items()], by_need)
                # Author may already have proposed a cited external exercise
                # from preplanned evidence. A late refusal must enter the same
                # path-pruning authority as every other withheld exercise.
                for phase_index, phase in enumerate((authored.get("plan") or {}).get("phases") or []):
                    for exercise_index, exercise in enumerate(phase.get("exercises") or []):
                        need_id = str(exercise.get("need_id") or "")
                        if need_id in blocked and not exercise.get("exercise_id"):
                            path = f"phases.{phase_index}.exercises.{exercise_index}"
                            outcome.withheld_reasons[path] = REASON_REFINEMENT_BLOCKED
                            if path not in outcome.withheld_paths:
                                outcome.withheld_paths.append(path)
                gaps = [g for g in gaps if g['need_id'] not in blocked]
                outcome.registry_offered = len(candidates)
                outcome.registry_pool_ids = [str(row.exercise_id) for row in candidates]
                # WHY A NEED ENDS WITHOUT AN EXERCISE IS ITS SEARCH RECEIPT (EXT):
                # capped, timed out, source unavailable, no results, or retrieved
                # evidence the author did not find supportive - never one constant.
                receipts = conditional_gap_reasons(
                    outcome.registry_targeting.get("conditional_evidence") or [],
                    planned_ids=[str(q.get("query_id") or "") for q in getattr(run, "planned", None) or []],
                    capped_ids=[str(q.get("query_id") or "") for q in getattr(run, "capped", None) or []],
                    gaps=outcome.evidence_gaps,
                    pack_query_ids=[qid for article in pack for qid in article.query_ids],
                )
                pack = await self._fill_registry_gaps(
                    outcome=outcome,
                    gaps=gaps,
                    by_need=by_need,
                    authored=authored,
                    statements=statements,
                    pack=pack,
                    assessment=assessment,
                    target_language=target_language,
                    signal=signal,
                    refined=refined, candidates=candidates, need_decisions=need_decisions,
                    receipts=receipts,
                )

        # An instruction/video gap does not erase a clinically useful registry
        # exercise. Search shared registry media first, then bounded public
        # source APIs; returned assets/documents stay quarantined.
        from app.features.plan_generation.application.registry_assets import discover_missing_assets
        # V2: videos are resolved once, after admission (_resolve_media_gaps), never from the row here.
        run.media_gap_queries = {
            str(g["need_id"]): str(g.get("external_query", {}).get("search_intervention") or "") for g in gaps
        }
        asset_receipts = await discover_missing_assets(
            self._exercises, authored.get("plan") or {},
            {row.exercise_id: row for row in candidates}, deadline=self._generation_deadline,
            gap_queries=run.media_gap_queries, known_identifiers=run.known_identifiers,
            kinds=("exercise", "instruction"),
        )
        if asset_receipts:
            outcome.registry_targeting["asset_retrieval"] = asset_receipts
            asset_paths = sorted({path for item in asset_receipts for path in item["paths"]})
            outcome.findings.append({
                "kind": "registry_asset_review_required", "outcome": "DOCTOR_ATTENTION",
                "detail": "Missing exercise instructions or demonstration assets require source and rights review; discovered assets are not approved content.",
                "paths": asset_paths,
                "subjects": subjects_for(asset_paths, plan=authored.get("plan") or {}),
                "asset_requests": [{key: item[key] for key in
                    ("request_id", "asset_type", "registry_id", "language", "state", "source")}
                    for item in asset_receipts],
            })

        # The patient-fact ids a statement may cite are the ones THIS run holds:
        # the record's source ids and the sources layer 1's facts cite. Anything
        # else is an invention with a plausible name (Codex finding 8).
        patient_fact_ids = (
            {str(s) for s in source_ids}
            | {
                str(fact.get("source_id") or "")
                for fact in (assessment.get("facts") or [])
                if isinstance(fact, dict)
            }
            | {
                str(fact.get(key) or "")
                for fact in (assessment.get("facts") or [])
                if isinstance(fact, dict)
                for key in ("fact_id", "id")
                if fact.get(key)
            }
        )
        patient_fact_ids.discard("")
        source_violations = body_source_violations(
            authored.get("plan") or {},
            evidence_ids={item.pmid for item in pack},
            registry_ids={item.exercise_id for item in candidates},
            fact_ids=patient_fact_ids,
        )
        # THE AUTHORED PHASES AGAINST CALL 1'S PHASING ANSWER (owner decision
        # PL-2). A difference is named for the doctor; no phase is added,
        # removed or rewritten by the server.
        need = assessment.get("_progression_need") or {}
        if need:
            expected = len(need.get("phases") or []) if need.get("phased") else 1
            authored_phases = [p for p in (authored.get("plan") or {}).get("phases") or [] if isinstance(p, dict)]
            if expected and len(authored_phases) != expected:
                outcome.findings.append(
                    {
                        "kind": "phase_structure_differs_from_assessment",
                        "outcome": "PROCEED",
                        "detail": (
                            f"the assessment stated {expected} phase(s) for this patient "
                            f"and the plan has {len(authored_phases)}; review the phase structure"
                        ),
                        "paths": ["phases"],
                        "subjects": subjects_for(["phases"], plan=authored.get("plan") or {}),
                    }
                )
        # AN UNOFFERED EXERCISE ID IS WITHHELD, NOT FATAL (owner decision
        # V2-N1/W4-d, ledger/decisions.md). One stale or invented registry id
        # used to stop the whole run here after two paid calls. The exercise
        # is never delivered under an identity the registry did not offer,
        # nor relabelled as AI content (RG-3): its id is cleared so binding
        # cannot mistake it for a catalogue row, the exercise is withheld and
        # pruned with the verifier's refusals, and the doctor is told. Every
        # other invalid source id keeps the stop below.
        # Read on the plan AS AUTHORED, before an unoffered id is cleared below.
        uncited_authored = uncited_authored_exercises(
            authored.get("plan") or {}, statements, {item.pmid for item in pack}
        )
        need_unbound = (
            need_binding_violations(authored.get("plan") or {}, by_need, need_decisions) if by_need else {}
        )
        unoffered = {
            match.group(1): path
            for path in source_violations
            if (match := re.fullmatch(r"(phases\.\d+\.exercises\.\d+)\.(?:exercise_id|registry_id)", path))
        }
        if unoffered:
            source_violations = [path for path in source_violations if path not in unoffered.values()]
            subjects = subjects_for(sorted(unoffered), plan=authored.get("plan") or {})
            for exercise_path in unoffered:
                _, phase_index, _, exercise_index = exercise_path.split(".")
                exercise = authored["plan"]["phases"][int(phase_index)]["exercises"][int(exercise_index)]
                exercise["exercise_id"] = None
                exercise.pop("registry_id", None)
                outcome.withheld_reasons[exercise_path] = "registry:UNOFFERED_EXERCISE_ID"
                if exercise_path not in outcome.withheld_paths:
                    outcome.withheld_paths.append(exercise_path)
            outcome.findings.append(
                {
                    "kind": "unoffered_registry_exercise_withheld",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(unoffered)} exercise(s) named a registry id that was not offered "
                        "for this patient; each was withheld from the plan and the doctor may "
                        "add a registry exercise in its place"
                    ),
                    "paths": sorted(unoffered),
                    "subjects": subjects,
                }
            )
        # A REGISTRY EXERCISE SERVES THE NEED IT WAS OFFERED FOR (SPEC-FORCE-
        # MATCH). An offered id named under no need, under a need that did not
        # offer it, or under a need declared NO_INTERNAL_FIT is withheld like an
        # unoffered one: never re-labelled, never delivered under that need.
        need_unbound = {path: reason for path, reason in need_unbound.items() if path not in unoffered}
        if need_unbound:
            plan_now = authored.get("plan") or {}
            subjects = subjects_for(sorted(need_unbound), plan=plan_now)
            for exercise_path, reason in need_unbound.items():
                outcome.withheld_reasons[exercise_path] = reason
                if exercise_path not in outcome.withheld_paths:
                    outcome.withheld_paths.append(exercise_path)
            outcome.findings.append({
                "kind": REGISTRY_EXERCISE_NEED_UNBOUND_WITHHELD,
                "outcome": "DOCTOR_ATTENTION",
                "detail": (
                    f"{len(need_unbound)} library exercise(s) did not name a need they were offered "
                    "for and were withheld from the plan"
                ),
                "paths": sorted(need_unbound),
                "subjects": subjects,
            })
        # AN EXERCISE OUTSIDE THE REGISTRY CITES RETRIEVED EVIDENCE OR IS WITHHELD
        # (SPEC-NO-INVENTED-EXERCISES, owner rule). Measured on 22 replayed
        # staging plans: 17 exercises written from model memory in 7 plans, every
        # one with a registry equivalent. The server enforces it here, not the
        # verifier alone.
        uncited_authored = [path for path in uncited_authored if path not in unoffered]
        if uncited_authored:
            subjects = subjects_for(sorted(uncited_authored), plan=authored.get("plan") or {})
            for exercise_path in uncited_authored:
                outcome.withheld_reasons[exercise_path] = REASON_AUTHORED_UNCITED
                if exercise_path not in outcome.withheld_paths:
                    outcome.withheld_paths.append(exercise_path)
            outcome.findings.append({
                "kind": AUTHORED_EXERCISE_UNCITED_WITHHELD,
                "outcome": "DOCTOR_ATTENTION",
                "detail": (
                    f"{len(uncited_authored)} exercise(s) outside the exercise library cited no "
                    "retrieved published source and were withheld from the plan"
                ),
                "paths": sorted(uncited_authored),
                "subjects": subjects,
            })
        if source_violations:
            outcome.withheld_paths.extend(source_violations)
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.UNKNOWN_ID_REFERENCED,
                    "The plan body cites sources absent from this episode: "
                    + ", ".join(source_violations[:6]),
                ),
                started,
            )
        # The independent verifier must see the exact canonical text that can
        # be delivered, not the author's synonym followed by a later rewrite.
        try:
            authored["plan"], _, rebound = bind_media(
                authored.get("plan") or {},
                {row.exercise_id: row for row in candidates},
                target_language,
                include_media=False,
            )
        except RegistryTranslationUnavailable as exc:
            return self._stop(
                outcome, fp.decide(fp.FailureKind.REGISTRY_BINDING_MISSING, str(exc)), started
            )
        outcome.registry_names_rebound.extend(rebound)
        run.pack = pack
        run.patient_fact_ids = patient_fact_ids
        return None

    async def _admit_claims(self, run: _RunState) -> CandidateOutcome | None:
        """Admit the author's statements and build the server's leaf questions for layer 3."""
        authored = run.authored
        candidates = run.candidates
        localized_claims = run.localized_claims
        outcome = run.outcome
        pack = run.pack
        patient_fact_ids = run.patient_fact_ids
        started = run.started
        statements = run.statements
        # ADMIT THE AUTHOR'S STATEMENTS FIRST, ALL OF THEM. Every citation is
        # membership-checked here, including statements that will fold into a
        # server leaf question; a folded statement is still the author's claim.
        kept, withheld, model_authored = self._admit_statements(
            statements, pack, candidates, patient_fact_ids=patient_fact_ids
        )
        authored_any = any(isinstance(s, dict) for s in statements)
        # AN AUTHOR WHOSE EVERY OWN CLAIM WAS WITHHELD HAS NOT AUTHORED A PLAN.
        # The server's leaf questions would still be askable, but a body whose
        # every citation was invented is not one to verify leaf by leaf.
        # Only an INVENTED citation is that: an id the server never supplied. A
        # statement the author withheld itself (support_state UNSUPPORTED, "how
        # the author withholds instead of guessing") or one that cites nothing
        # invented nothing: the plan goes to the verifier leaf by leaf with those
        # constraints, and each unsupported leaf is withheld on its own (contract
        # conformance, 2026-10-12: the wire admits both, and the run stopped as
        # unknown_id_referenced). Which ids exist is the job's identity (S8), so
        # an invention stays the server's to judge here.
        if authored_any and not kept and _invented_citations(statements, kept, withheld):
            outcome.withheld_paths.extend(path for path, _ in withheld)
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.UNKNOWN_ID_REFERENCED,
                    f"every authored claim was withheld: {[p for p, _ in withheld][:6]}",
                ),
                started,
            )
        # THE SERVER ASKS ABOUT EVERY LEAF, built from the statements that
        # survived admission: each leaf question carries the author's admitted
        # support for that path, and a statement at the leaf path folds in.
        # THE REGISTRY SPEAKS FOR ITSELF. For every exercise bound to a
        # registry row the server states the row's dose range against the
        # prescribed dose as REGISTRY support; the author is not paid to.
        kept.extend(
            registry_support_statements(
                authored.get("plan") or {}, {row.exercise_id: row for row in candidates}
            )
        )
        # Citation membership and unresolved clinical requirements are separate.
        # Rejecting a missing/invented source must not erase the author's Doctor
        # question. These constraint objects carry no provenance and cannot
        # admit that rejected citation as support.
        authored_constraints = [
            {
                "claim_path": str(row.get("claim_path") or ""),
                "support_state": str(row.get("support_state") or "SUPPORTED"),
                "missing_support": list(row.get("missing_support") or []),
                "clarification_request": str(row.get("clarification_request") or ""),
            }
            for row in statements
            if (
                row.get("support_state") == "UNSUPPORTED"
                or any(str(value or "").strip() for value in row.get("missing_support") or [])
                or str(row.get("clarification_request") or "").strip()
            )
        ]
        kept = with_plan_leaf_claims(
            kept, authored.get("plan") or {}, authored_constraints=authored_constraints
        )
        author_constraints_by_path = {
            row["claim_path"]: row["authored_constraints"]
            for row in kept if row.get("authored_constraints")
        }
        # PROGRESSION CRITERIA CITE A SOURCE OR ARE MARKED UNSOURCED (owner
        # decision HX F8c, ledger/decisions.md). Prose stays prose; what the
        # server adds is whether any admitted statement cites a source for it.
        cited_channels = {"GENERAL_EVIDENCE", "REGISTRY", "PATIENT_FACT", "CLINICIAN_FACT"}
        unsourced_progression = {
            str(row.get("claim_path"))
            for row in kept
            if row.get("server_leaf")
            and re.fullmatch(r"phases\.\d+\.progression_criteria", str(row.get("claim_path") or ""))
            and not any(
                isinstance(support, dict)
                and str((support.get("provenance") or {}).get("channel") or "") in cited_channels
                for support in row.get("support") or []
            )
        }
        kept.extend(localized_claims)
        # Admission refusals are the author's statements, disclosed on the
        # record; they do not by themselves remove a plan leaf, because the
        # server's own question about that leaf is still put to the verifier.
        for path, reason in withheld:
            outcome.withheld_reasons.setdefault(path, f"admission:{reason}")
        outcome.withheld_paths.extend(path for path, _ in withheld)
        # Origin belongs to the actual body, even when the author supplied no
        # exercise side statement and the server created its leaf claim. A
        # synthetic side-statement path must not invent an extra exercise.
        model_authored = [
            str(exercise.get("name") or f"phases.{phase_index}.exercises.{exercise_index}")
            for phase_index, phase in enumerate((authored.get("plan") or {}).get("phases") or [])
            for exercise_index, exercise in enumerate(phase.get("exercises") or [])
            if not (exercise.get("exercise_id") or exercise.get("registry_id"))
        ]
        outcome.model_authored_exercises.extend(model_authored)

        # THE SAME SILENCE, REACHED A SECOND WAY. If every statement was
        # withheld for citing something invented, nothing remains to verify and
        # the run must hold rather than deliver an empty plan.
        if not kept:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.UNKNOWN_ID_REFERENCED,
                    f"every authored claim was withheld: {outcome.withheld_paths[:6]}",
                ),
                started,
            )

        # The author's safety wording as authored, before any repair touches
        # it: what the doctor is offered if verification does not support it.
        authored_safety = json.loads(
            json.dumps(
                {
                    key: (authored.get("plan") or {}).get(key)
                    for key in sorted(DOCTOR_COMPLETABLE_SECTIONS)
                },
                ensure_ascii=False,
            )
        )
        coverage_claims = json.loads(json.dumps(kept, ensure_ascii=False))
        run.author_constraints_by_path = author_constraints_by_path
        run.authored_safety = authored_safety
        run.coverage_claims = coverage_claims
        run.kept = kept
        run.unsourced_progression = unsourced_progression
        run.withheld = withheld
        return None

    async def _verify_artifact(self, run: _RunState) -> CandidateOutcome | None:
        """Layer 3: independent verification; an unanswered claim is withheld, a wrong-script leaf is made repairable."""
        assessment = run.assessment
        authored = run.authored
        candidates = run.candidates
        kept = run.kept
        original_sources = run.original_sources
        outcome = run.outcome
        pack = run.pack
        report = run.report
        signal = run.signal
        started = run.started
        statements = run.statements
        target_language = run.target_language
        # ── LAYER 3: VERIFY ───────────────────────────────────────────────
        await report(LLMFunction.VERIFY_COMPLETE_ARTIFACT.value)
        signal = dataclasses_replace(signal, claim_count=len(kept))
        if outcome.presentation_master:
            # AUDITOR R7: the registry's reviewed four-language texts the plan
            # presents are judged in this same call, beside the author's
            # translations. A reviewed text replaces any author translation of
            # the same English, so exactly the presented text is judged.
            from .plan_presentations import _registry_bindings, registry_presentation_pairs

            reviewed = registry_presentation_pairs(_registry_bindings(authored.get("plan") or {}, candidates))
            merged = {english: dict(texts) for english, texts in outcome.presentation_texts.items()}
            for english, texts in reviewed.items():
                merged.setdefault(english, {}).update(texts)
            outcome.presentation_texts = merged
        verdicts, calls = await self._verify(
            statements=kept,
            citation_statements=statements,
            assessment=assessment,
            pack=pack,
            target_language=target_language,
            signal=signal,
            plan=authored.get("plan") or {},
            candidates=candidates,
            original_sources=original_sources,
            presentation_texts=outcome.presentation_texts if outcome.presentation_master else None,
        )
        outcome.presentation_fidelity = dict(getattr(self, "_presentation_fidelity", {}) or {})
        outcome.presentation_fidelity_unjudged = sorted(getattr(self, "_presentation_fidelity_unjudged", set()) or set())
        outcome.presentation_numeric_evidence = dict(getattr(self, "_presentation_numeric_evidence", {}) or {})
        outcome.presentation_issues = list(getattr(self, "_presentation_issues", []) or [])
        # Booked from the wall clock `_verify()` measured around its own
        # `asyncio.gather` (RC-11 fix round 2, Minor), not summed from the
        # batches' own latencies (fix round 1) and not the whole method (which
        # also bills dedup, evidence/registry trimming, JSON building, envelope
        # grading and alias expansion as LLM time). Concurrent batches overlap,
        # so summing their `latency_ms` double-counts the overlapped time; two
        # concurrent 30s batches are not 60s of wall time. The generic
        # per-call loop below skips this stage's key for the same reason.
        outcome.segment_seconds["llm:verify_complete_artifact"] = getattr(
            self, "_verify_gather_seconds", 0.0
        )
        outcome.calls.extend(calls)
        outcome.logical_stages += (LLMFunction.VERIFY_COMPLETE_ARTIFACT.value,)

        from .recommendation_coverage import coverage_schema
        # A claim the verifier did not answer is not a claim that passed.
        omission = fp.assess_model_output(
            payload={
                "contract_version": CONTRACT_VERSION,
                "policy_version": self._policy.policy_version,
                "verdicts": verdicts,
            },
            schema=coverage_schema(ARTIFACT_VERIFICATION_SCHEMA, [q["query_id"] for q in assessment.get("evidence_queries") or []]) if self._execution.explicit_need_states else ARTIFACT_VERIFICATION_SCHEMA,
            submitted_claim_paths=[str(s.get("claim_path")) for s in kept],
            verdicts=verdicts,
        )
        if omission is not None and omission.kind != fp.FailureKind.VERIFIER_OMITTED_CLAIM:
            # A malformed envelope is not silence about one claim; it still stops.
            return self._stop(outcome, omission, started)
        if omission is not None:
            # A CLAIM NOBODY ANSWERED IS WITHHELD, AND SAID SO (C4). The run does
            # not stop: a leaf without a verdict is pruned below with every other
            # uncovered leaf, and validation decides whether what remains is a plan.
            answered = {str(row.get("claim_path") or "") for row in verdicts}
            unanswered = [
                str(s.get("claim_path")) for s in kept if str(s.get("claim_path")) not in answered
            ]
            outcome.withheld_paths.extend(unanswered)
            for path in unanswered:
                outcome.withheld_reasons.setdefault(path, "verification:NO_VERDICT")
            outcome.findings.append(
                {
                    "kind": fp.FailureKind.VERIFIER_OMITTED_CLAIM.value,
                    "outcome": "PROCEED",
                    "detail": omission.detail,
                    "paths": unanswered,
                    "subjects": subjects_for(unanswered, plan=authored.get("plan") or {}),
                }
            )
            kept = [s for s in kept if str(s.get("claim_path")) in answered]

        # NO SERVER SCRIPT CHECK WRITES A VERDICT (root 4.3, P6). A Cyrillic-ratio
        # detector (language_check) used to inject a repairable LANGUAGE_MEANING_ERROR
        # here for every leaf it scored as the wrong script, and the delivery step
        # withheld what the repair did not fix: an alert quoting the patient's own
        # Cyrillic words left the English master, English instructions left a
        # uz-Cyrl plan. Language is the verifier's judgement: its verdicts on the
        # plan and its presentation_fidelity of every presented translation.
        offered_ids = {item.exercise_id for item in candidates}
        run.kept = kept
        run.offered_ids = offered_ids
        run.signal = signal
        run.verdicts = verdicts
        return None

    async def _scope_repair(self, run: _RunState) -> CandidateOutcome | None:
        """What the one bounded repair may touch, and whether the budget and deadline can fund it and its recheck."""
        authored = run.authored
        candidates = run.candidates
        kept = run.kept
        outcome = run.outcome
        verdicts = run.verdicts
        # ── the one repair, only for what a repair could fix ───────────────
        repair, why, repairable = needs_repair(verdicts)
        # THE PROGRAMME LENGTH IS CONFIRMED BY THE DOCTOR, NEVER REPAIRED.
        # The timeline is never pruned (below): a refused length is delivered
        # as authored and approval waits for the doctor (TIMELINE_AWAITING_DOCTOR),
        # whatever a repair returns. So a repair of it could only cost money
        # and, when its patch was later refused, overwrite the authored value
        # the finding names as delivered. Measured on deployed staging (engine
        # 59eb4abf): job 2403fc0e bought a repair (13,233 input tokens, $0.072)
        # for its one refused claim, the length, and it answered ABSTAIN; since
        # 2026-09-29 nine repairs touched the timeline and none produced a
        # verified one; job 5ed9e873 delivered a recheck-refused repaired length.
        # Calendar fields are the doctor's, never a repair (C.6-1); with the
        # length, they leave the repair set whatever the verifier said.
        length_paths = set(timeline_paths(authored.get("plan") or {})) | set(PLAN_FIELD_SEMANTICS)
        if length_paths.intersection(repairable):
            repairable = [path for path in repairable if path not in length_paths]
            if not repairable:
                repair = False
                why = "only the programme length was refused; the doctor confirms it, nothing to repair"
        leaf_paths = set(consequential_plan_leaves(authored.get("plan") or {}))
        # Freeze content authority before statement repair/withholding changes
        # the record. Admission and author-statement refusals remain disclosed,
        # but only the independently asked content verdict can delete a leaf.
        refused_content_paths = {
            str(row.get("claim_path"))
            for row in verdicts
            if str(row.get("claim_path")) in leaf_paths and str(row.get("verdict")) != "SUPPORTED"
        }
        # THE AUTHOR'S SENTENCES BENEATH A LEAF ARE NOT LEAVES. The patch
        # contract can replace a server leaf (typed JSON) or a prose
        # `statements.*` claim, and nothing else; an author statement filed
        # under `safety_alerts.1` or `uncertainty.0` is neither. Such a
        # rejected sentence used to cancel the whole repair (the gate below
        # treated it as an unknown selector), which is how ten repairable
        # findings became a hold on staging job d997a4cd (2026-09-06). The
        # sentence is the author's justification: when it names content the
        # plan delivers, `_verify` has already made its refusal the leaf's own
        # verdict (LM-9), so the leaf is repaired, withheld or drafted with
        # every other refused leaf and only the sentence is folded here. A
        # sentence naming nothing the plan delivers is withheld and the leaf
        # stands on its own verdict. `prune_plan` removes enumerated units,
        # never a sentence's sub-path.
        folded_sentences: list[str] = []
        for path in list(repairable):
            if path.startswith("statements.") or path in leaf_paths:
                continue
            parent = next((leaf for leaf in leaf_paths if path.startswith(leaf + ".")), None)
            if parent is None:
                continue  # an unknown selector: the gate below refuses the repair
            folded_sentences.append(path)
            repairable.remove(path)
        if folded_sentences:
            outcome.withheld_paths.extend(folded_sentences)
            kept = [s for s in kept if str(s.get("claim_path")) not in set(folded_sentences)]
            verdicts = [
                row for row in verdicts if str(row.get("claim_path")) not in set(folded_sentences)
            ]
            if not repairable:
                repair = False
                why = "only author sentences beneath verified leaves were rejected; withheld, nothing to repair"
        # Never purchase a correction for an unknown selector or a parent whose
        # accepted descendant would be modified as a side effect. DROP THOSE
        # PATHS, NOT THE REPAIR.
        #
        # This set `repair = False` for the whole gate, so one path naming
        # nothing the repair could act on cancelled every path it could:
        # production job 28bcc48c (2026-09-07) listed `reassessment`,
        # `phases.1.exercises.0` and `plan_metadata.start_date` as repairable,
        # skipped on the first, and withheld the other two. The doctor lost an
        # exercise from phase two and the plan's start date to a selector that
        # was never the repair's business.
        #
        # A RECURRENCE, not a new defect: cae6fe8 fixed this exact shape for
        # unrepairable claims and the branch below it kept the old behaviour.
        # The unfit paths are withheld and disclosed, exactly as an unrepairable
        # one is, and the repair proceeds on what is left.
        unknown_selectors = [
            path
            for path in repairable
            if not path.startswith("statements.") and path not in leaf_paths
        ]
        if unknown_selectors:
            repairable = [path for path in repairable if path not in set(unknown_selectors)]
            outcome.withheld_paths.extend(unknown_selectors)
            for path in unknown_selectors:
                outcome.withheld_reasons.setdefault(path, "repair:NO_SUCH_LEAF")
            kept = [s for s in kept if str(s.get("claim_path")) not in set(unknown_selectors)]
            outcome.findings.append(
                {
                    "kind": "unrepairable_claims_withheld",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(unknown_selectors)} rejected path(s) named no plan leaf or statement "
                        f"and were withheld rather than repaired: {unknown_selectors[:4]}"
                    ),
                    "paths": list(unknown_selectors),
                    "subjects": subjects_for(list(unknown_selectors), plan=authored.get("plan") or {}),
                }
            )
            if not repairable:
                repair = False
                why = (
                    f"every rejected path named no plan leaf or statement; "
                    f"withheld: {unknown_selectors[:4]}"
                )
            else:
                why = (
                    f"{len(repairable)} repairable claim(s); "
                    f"{len(unknown_selectors)} path(s) named no leaf and were withheld"
                )
        for row in list(getattr(self, "_possibly_missing_domains", []) or []):
            outcome.findings.append(
                {
                    "kind": "domain_possibly_missing",
                    "outcome": "PROCEED",
                    "detail": f"{row['domain']}: {row['reason']}".rstrip(": "),
                    "subject": row["domain"],
                    "subject_source": "plan",
                    "source_ids": list(row["source_ids"]),
                }
            )
        folded_sections = list(getattr(self, "_folded_section_verdicts", []) or [])
        if folded_sections:
            outcome.gates.append(
                {
                    "gate": "granularity",
                    "decision": "folded",
                    "reason": "the server asked per item; these verdicts answered per section",
                    "folded_section_verdicts": folded_sections,
                }
            )
        promoted_refusals = list(getattr(self, "_promoted_descendant_refusals", []) or [])
        if promoted_refusals:
            outcome.gates.append(
                {
                    "gate": "granularity",
                    "decision": "promoted",
                    "reason": "a refused path holding delivered content governs the leaf it belongs to",
                    "promoted_descendant_refusals": promoted_refusals,
                }
            )
        outcome.gates.append(
            {
                "gate": "repair",
                "decision": "run" if repair else "skipped",
                "reason": why,
                "repairable": list(repairable),
                "unrepairable": [
                    str(row.get("claim_path"))
                    for row in verdicts
                    if str(row.get("verdict")) != "SUPPORTED"
                    and str(row.get("claim_path")) not in set(repairable)
                ],
                "folded_sentences": folded_sentences,
            }
        )
        if repair:
            # EXACTLY THREE PAID CALLS (owner, 2026-10-09): no repair and no
            # recheck is ever bought, whatever a policy allows. Every rejected
            # claim is withheld and disclosed below; the doctor decides.
            repair = False
            outcome.gates[-1].update(
                decision="skipped",
                reason="Exactly three paid calls: rejected claims are withheld for the doctor, never repaired.",
            )
        if repair and physical_calls_available() < 2:
            repair = False
            outcome.gates[-1].update(
                decision="skipped",
                reason="the remaining request budget cannot fund both repair and independent recheck; rejected claims are withheld",
            )
        remaining_s = generation_seconds_remaining(self._generation_deadline)
        if repair and remaining_s is not None and remaining_s < 2 * MIN_PROVIDER_CALL_SECONDS:
            # THE DEADLINE IS A BUDGET, NOT A VERDICT. What remains of the one
            # generation deadline cannot fund a repair AND its independent
            # recheck, so neither is bought: every rejected claim is withheld
            # and disclosed below, and the verified rest of the plan is
            # delivered - never a timed-out job.
            repair = False
            outcome.gates[-1].update(
                decision="skipped",
                reason="the generation deadline cannot fund both repair and independent recheck; rejected claims are withheld",
                remaining_seconds=round(max(0.0, remaining_s), 1),
            )
        if repair:
            # These content refusals are outside the existing repair contract.
            # If their removal already breaks the final body invariant, a
            # correction to other paths cannot produce a deliverable plan.
            # Use the same pruning/validation boundary on a copy; script-only
            # findings never reach here (root 4.3: no server script verdict).
            irreversible = refused_content_paths - set(repairable) - _CAP_DELIVERED_UNVERIFIED
            # A registry exercise the verifier could not support is a draft
            # for the doctor, not an irreversible loss (job f877d26c).
            irreversible -= set(
                draftable_exercise_refusals(
                    authored.get("plan") or {},
                    {row.exercise_id: row for row in candidates},
                    verdicts,
                    irreversible,
                )
            )
            impossible = (
                validate_plan_body(
                    prune_plan(authored.get("plan") or {}, irreversible),
                    doctor_completable=True,
                )
                if irreversible
                else []
            )
            if impossible:
                outcome.withheld_paths.extend(sorted(irreversible))
                for row in verdicts:
                    path = str(row.get("claim_path"))
                    if path in irreversible:
                        outcome.withheld_reasons.setdefault(
                            path, "verify:" + str(row.get("verdict"))
                        )
                outcome.gates[-1].update(
                    decision="skipped",
                    reason="irreversible content refusals already make the final plan incomplete",
                    irreversible_paths=sorted(irreversible),
                    body_problems=impossible,
                )
                # NEVER-FAIL d18 (B2B): no repair is bought, the refused
                # content stays withheld, and the run goes on to deliver its
                # verified remainder at the final boundary.
                repair = False
        run.kept = kept
        run.refused_content_paths = refused_content_paths
        run.repair = repair
        run.repairable = repairable
        run.verdicts = verdicts
        return None

    async def _repair_and_recheck(self, run: _RunState) -> CandidateOutcome | None:
        """The one repair and its independent recheck, or, without a repair, every refused claim withheld."""
        assessment = run.assessment
        authored = run.authored
        call = run.call
        candidates = run.candidates
        kept = run.kept
        original_sources = run.original_sources
        outcome = run.outcome
        pack = run.pack
        patient_fact_ids = run.patient_fact_ids
        refused_content_paths = run.refused_content_paths
        repair = run.repair
        repairable = run.repairable
        report = run.report
        signal = run.signal
        started = run.started
        target_language = run.target_language
        verdicts = run.verdicts
        if repair:
            # THE REPAIR BELONGS TO LAYER 3. It is a physical call, recorded
            # and budgeted as one, but it adds no logical layer: the layer that
            # rejected the claim is the layer fixing it, once. It is reported
            # as a durable step inside the verifying phase, so the doctor's
            # screen can say "resolving verification findings" from the record
            # rather than from a guess (spec 4.6); a refresh lands on the same
            # state.
            await report("repair_rejected_artifact_paths")
            try:
                patches, call = await self._repair(
                    repairable,
                    kept,
                    verdicts,
                    pack,
                    signal,
                    target_language,
                    assessment=assessment,
                    candidates=candidates,
                    plan=authored.get("plan") or {},
                )
            except LayerCallFailed as exc:
                # THE CAP IS A BUDGET, NOT A VERDICT. Three layers spend the
                # three requests `MAX_PHYSICAL_CALLS_PER_JOB` allows, so the
                # repair is refused before dispatch -- and that refusal failed
                # a verified plan outright (staging job 5b23e5f7, 2026-09-23).
                # A repair that fixed nothing has an outcome already: the
                # branch below withholds every rejected claim, WITHHELD, NOT
                # FATAL. Any other failure is still a failure.
                if technical_failure_summary(exc)["code"] == "PHYSICAL_CALL_CAP_REACHED":
                    repair = False
                    outcome.gates[-1].update(
                        decision="skipped",
                        reason="the generation's provider-request cap was spent before the repair; "
                        "rejected claims are withheld instead",
                    )
                elif optional_call_may_be_abandoned(exc):
                    # A REPAIR THAT DID NOT FINISH FIXED NOTHING: the rejected
                    # claims are withheld exactly as if it had never been
                    # bought (staging b3f751d6). Its spend is still recorded.
                    _account_abandoned_call(outcome, exc)
                    repair = False
                    outcome.gates[-1].update(
                        decision="not_completed",
                        reason="the repair did not finish inside the generation deadline or its "
                        "provider failed; rejected claims are withheld instead",
                        failure=exc.decision.kind.value,
                    )
                else:
                    raise
        if repair:
            outcome.calls.append(call)
            outcome.repair_used = True
            narrowed: dict[str, str] = {}
            kept, repaired, dropped = self._apply_patches(
                kept,
                patches,
                pack,
                rejected=repairable,
                candidates=candidates,
                patient_fact_ids=patient_fact_ids,
                plan=authored.get("plan") or {},
                narrowed=narrowed,
                target_language=target_language,
            )
            for path, reason in narrowed.items():
                outcome.withheld_reasons[path] = "repair:" + reason
            outcome.repaired_paths.extend(repaired)
            outcome.withheld_paths.extend(dropped)
            # NAMES ARE BOUND AGAIN ONLY WHERE THE REPAIR CHANGED AN EXERCISE
            # (HX F-G14). Every exercise was bound to its registry name before
            # verification; a repair that patched prose left each of them as
            # bound, and binding them again was the same work on the same input.
            if any(touches_exercises(path) for path in repaired):
                try:
                    authored["plan"], _, rebound = bind_media(
                        authored.get("plan") or {},
                        {row.exercise_id: row for row in candidates},
                        target_language,
                        include_media=False,
                    )
                except RegistryTranslationUnavailable as exc:
                    return self._stop(
                        outcome, fp.decide(fp.FailureKind.REGISTRY_BINDING_MISSING, str(exc)), started
                    )
                outcome.registry_names_rebound.extend(rebound)
            if dropped:
                # WITHHELD, NOT FATAL. A claim the repair could not fix from the
                # supplied support is removed from the plan and disclosed. The
                # concern this branch used to hold for - a removed exercise
                # leaving dependent goals or phase criteria behind - is NOT
                # answered by `prune_plan`, which removes only the enumerated
                # leaves and the medication-identity closure (ledger C2-5):
                # prose that mentions a removed exercise stays, and the doctor
                # reviews it with the withheld item named. `validate_plan_body`
                # requires the sections a plan must have, and the domain entity
                # grades the body. If what remains is not
                # a plan, that is a typed failure; it is not a reason to refuse
                # a doctor the rest of a sound draft (staging job 4ac2b65d,
                # 2026-09-06: held over one phase duration).
                for path in dropped:
                    outcome.withheld_reasons.setdefault(path, "repair:UNREPAIRED")
                outcome.findings.append(
                    {
                        "kind": "unrepaired_claims_withheld",
                        "outcome": "PROCEED",
                        "detail": (
                            f"{len(dropped)} rejected claim(s) could not be repaired from the supplied "
                            f"support and were withheld from the plan: {list(dropped)[:4]}"
                        ),
                        "paths": list(dropped),
                        "subjects": subjects_for(list(dropped), plan=authored.get("plan") or {}),
                    }
                )

            # A REJECTION THE REPAIR IGNORED IS STILL A REJECTION.
            #
            # The repair is given the rejected paths and returns patches. It is
            # under no obligation to patch all of them, and it can return
            # nothing at all — and every path it passed over was still REJECTED
            # BY THE VERIFIER. Leaving those in the plan delivered exactly the
            # claims layer 3 refused, with a clean disposition and no trace,
            # because the code only ever looked at what came back rather than at
            # what was asked about. Silence from the repair is not consent.
            answered = set(repaired) | set(dropped)
            ignored = [path for path in repairable if path not in answered]
            if ignored:
                # Silence from the repair is still not consent: the claim is
                # withheld exactly as if it had been refused, and said so.
                outcome.withheld_paths.extend(ignored)
                for path in ignored:
                    outcome.withheld_reasons.setdefault(path, "repair:PASSED_OVER")
                kept = [s for s in kept if s["claim_path"] not in set(ignored)]
                outcome.findings.append(
                    {
                        "kind": "unrepaired_claims_withheld",
                        "outcome": "PROCEED",
                        "detail": f"the repair passed over {len(ignored)} rejected claim(s), which were withheld: {ignored[:4]}",
                        "paths": list(ignored),
                        "subjects": subjects_for(list(ignored), plan=authored.get("plan") or {}),
                    }
                )

            # A clinical HOLD/BLOCK became PROCEED with its review state before
            # authoring, and any other stop returned there: every run that
            # reaches the repair PROCEEDS. The "repair while HOLD" branch that
            # withheld repaired leaves unrechecked was dead (ledger HX E-14).
            recheck_impossible: list[str] = []
            if repaired:
                repaired_paths = list(dict.fromkeys(repaired))
                # Rechecking returns verdicts, never replacement values. Once
                # this one repair abstains on mandatory content, no recheck can
                # restore it. Apply the EXISTING final-body rules on a copy
                # before buying work whose result cannot change that failure.
                # Script-only omissions have a separate doctor-writes exemption
                # at the final boundary; leave them to that boundary unchanged.
                # Only plan content can make the body incomplete. A refused
                # author statement (statements.N) is withheld and disclosed,
                # but it is not a plan leaf: passing it to prune_plan raised
                # "not a server-enumerated clinical leaf" and crashed a run
                # that should have delivered with the statement withheld. The
                # filter is prune_plan's own contract (include_empty=True).
                irreversible = (
                    (set(dropped) | set(ignored)) - _CAP_DELIVERED_UNVERIFIED
                ) & set(consequential_plan_leaves(authored.get("plan") or {}, include_empty=True))
                irreversible -= set(
                    draftable_exercise_refusals(
                        authored.get("plan") or {},
                        {row.exercise_id: row for row in candidates},
                        verdicts,
                        irreversible,
                    )
                )
                impossible = (
                    validate_plan_body(
                        prune_plan(authored.get("plan") or {}, irreversible),
                        doctor_completable=True,
                    )
                    if irreversible
                    else []
                )
                if impossible:
                    outcome.withheld_paths.extend(repaired_paths)
                    outcome.repaired_paths = []
                    outcome.gates.append(
                        {
                            "gate": "recheck",
                            "decision": "skipped",
                            "reason": "irreversibly withheld content already fails final body validation",
                            "irreversibly_withheld_paths": sorted(irreversible),
                            "body_problems": impossible,
                        }
                    )
                    # NEVER-FAIL d18 (B2B): the unrechecked repairs stay
                    # withheld (their first verdicts stand) and the run goes on
                    # to deliver its verified remainder at the final boundary.
                    recheck_impossible = list(impossible)
            if repaired and not recheck_impossible:
                kept, verdicts = await self._recheck_repairs(
                    kept=kept,
                    verdicts=verdicts,
                    repaired_paths=repaired_paths,
                    refused_content_paths=refused_content_paths,
                    outcome=outcome,
                    authored=authored,
                    assessment=assessment,
                    pack=pack,
                    candidates=candidates,
                    signal=signal,
                    target_language=target_language,
                    original_sources=original_sources,
                    report=report,
                )
        else:
            unsupported = [
                str(row.get("claim_path"))
                for row in verdicts
                if str(row.get("verdict")) != "SUPPORTED"
            ]
            if unsupported:
                # NAME THE STOP. This set the disposition and left `failure`
                # None, so the pipeline's gravest outcome — layer 3 looked at a
                # claim and CONTRADICTED it — reached the worker, the ledger and
                # the doctor's screen as a hold with no reason. Every other
                # stopping path in this method names its kind; this one did not,
                # and a None there is indistinguishable from a stop nobody
                # explained.
                # WITHHELD, NOT FATAL — the same rule as every other
                # verification outcome. This branch runs when the repair did not
                # (nothing repairable, or a selector matching no leaf), and it
                # held a complete plan for any unsupported claim: staging job
                # c10bdae3 lost a whole English plan here. What decides the run
                # is the deterministic validation below, which reports honestly
                # if a required section really did empty.
                outcome.withheld_paths.extend(unsupported)
                refused_by_verifier = list(unsupported)
                for path in refused_by_verifier:
                    outcome.withheld_reasons.setdefault(path, "verification:UNSUPPORTED")
                if refused_by_verifier:
                    outcome.findings.append(
                        {
                            "kind": "unverified_claims_withheld",
                            "outcome": "PROCEED",
                            "detail": (
                                f"{len(refused_by_verifier)} claim(s) were not supported by verification "
                                "and were withheld from the plan: " + ", ".join(sorted(refused_by_verifier)[:5])
                            ),
                            "paths": list(refused_by_verifier),
                            "subjects": subjects_for(list(refused_by_verifier), plan=authored.get("plan") or {}),
                        }
                    )
                kept = [s for s in kept if s["claim_path"] not in set(unsupported)]
        run.kept = kept
        run.verdicts = verdicts
        return None

    async def _recheck_repairs(
        self,
        *,
        kept: list[dict[str, Any]],
        verdicts: list[dict[str, Any]],
        repaired_paths: list[str],
        refused_content_paths: set[str],
        outcome: CandidateOutcome,
        authored: dict[str, Any],
        assessment: dict[str, Any],
        pack: list[EvidenceArticle],
        candidates: Sequence[RegistryExercise],
        signal: CaseSignal,
        target_language: str,
        original_sources: Mapping[str, str],
        report: Any,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The one bounded recheck of what the repair changed, inside layer 3.

        Returns the claims still kept and the verdicts with the recheck's in place of the first ones
        for the changed paths; `refused_content_paths` and the outcome are updated in place.
        """
        # Only one semantic recheck, inside layer three. A patch is
        # not its own evidence: the independent verifier sees the
        # exact changed values and the complete surrounding plan.
        refreshed = with_plan_leaf_claims(kept, authored.get("plan") or {})
        scope = set(
            recheck_scope(repaired_paths, [str(s["claim_path"]) for s in refreshed])
        )
        recheck_claims = [s for s in refreshed if str(s["claim_path"]) in scope]
        # Changed paths first. A bounded envelope that cannot fit the
        # neighbourhood must withhold unanswered claims, not bless them.
        recheck_claims.sort(key=lambda s: str(s["claim_path"]) not in set(repaired_paths))
        await report(LayerOperation.BOUNDED_RECHECK.value)
        original_trim = dict(getattr(self, "_context_trim", {}))
        recheck_failure: str | None = None
        try:
            checked, check_calls = await self._verify(
                statements=recheck_claims,
                assessment=assessment,
                pack=pack,
                target_language=target_language,
                signal=signal,
                plan=authored.get("plan") or {},
                candidates=candidates,
                bounded_recheck=True,
                original_sources=original_sources,
            )
        except LayerCallFailed as exc:
            if not optional_call_may_be_abandoned(exc):
                raise
            # A RECHECK THAT DID NOT FINISH VERIFIED NOTHING. Every
            # repaired value is withheld as unverified (below, with
            # no verdict), the first verdicts of unchanged neighbours
            # stand, and the plan is delivered - never presented as
            # verified, never a failed job (staging b3f751d6).
            _account_abandoned_call(outcome, exc)
            recheck_failure = exc.decision.kind.value
            checked, check_calls = [], []
        self._context_trim = original_trim
        outcome.calls.extend(check_calls)
        outcome.segment_seconds["llm:recheck_repaired_artifact_paths"] = getattr(
            self, "_verify_gather_seconds", 0.0
        )
        by_path: dict[str, list[dict[str, Any]]] = {}
        for row in checked:
            by_path.setdefault(str(row.get("claim_path") or ""), []).append(row)
        accepted = {
            path
            for path in scope
            if len(by_path.get(path, [])) == 1
            and by_path[path][0].get("verdict") == "SUPPORTED"
        }
        # WHAT THE RECHECK MAY WITHHOLD. Only what the repair CHANGED
        # needs a fresh verdict: a repaired path the recheck does not
        # support is withheld. An unchanged neighbour is read only to
        # catch a contradiction the repair introduced; a different
        # opinion about content the first verifier already supported,
        # or no answer at all, keeps the first verdict (the contract in
        # recheck_scope). This withheld whole phases of verified
        # exercises on staging and failed the jobs as claim_unverified.
        # When the repair does contradict a verified neighbour, the new
        # and unverified side of the conflict - the repaired value -
        # is what is withheld.
        repaired_in_scope = scope & set(repaired_paths)
        contradicted_neighbours = {
            path
            for path in scope - repaired_in_scope
            if any(row.get("verdict") == "CONTRADICTED" for row in by_path.get(path, []))
        }
        conflicting_repairs = {
            repaired
            for repaired in repaired_in_scope
            for neighbour in contradicted_neighbours
            if neighbour == claim_neighbourhood(repaired)
            or neighbour.startswith(claim_neighbourhood(repaired) + ".")
        }
        rejected_after = (repaired_in_scope - accepted) | conflicting_repairs
        unchanged_kept = sorted(scope - repaired_in_scope)
        # A DISSENT IS KEPT AS A FINDING, NOT DISCARDED (LM-10). The
        # first verdict stands for unchanged content (above), but a
        # second verifier that refused content the plan delivers is a
        # disagreement the doctor must see: staging 9165eaad delivered
        # a recheck-refused `phases.0.regression_criteria` as plainly
        # verified, the dissent only in this operator gate.
        delivered_units = set(consequential_plan_leaves(authored.get("plan") or {}))
        dissenting_neighbours = sorted(
            path
            for path in scope - repaired_in_scope
            if path in delivered_units
            and any(
                str(row.get("verdict") or "") not in {"", "SUPPORTED"}
                for row in by_path.get(path, [])
            )
        )
        accepted = accepted - conflicting_repairs
        # Never keep a repaired path's old exemption after a refusal
        # or omission. The existing pruning boundary consumes this set.
        outcome.repaired_paths = [p for p in outcome.repaired_paths if p in accepted]
        outcome.withheld_paths.extend(sorted(rejected_after))
        refused_content_paths.update(
            rejected_after & set(consequential_plan_leaves(authored.get("plan") or {}))
        )
        for path in rejected_after:
            outcome.withheld_reasons[path] = (
                "recheck:CONTRADICTS_VERIFIED_NEIGHBOUR"
                if path in conflicting_repairs
                else (
                    "recheck:UNSUPPORTED"
                    if by_path.get(path)
                    else (
                        "recheck:NOT_COMPLETED" if recheck_failure else "recheck:NO_VERDICT"
                    )
                )
            )
        # The recheck's verdict replaces the first one only where the
        # content changed; an unchanged neighbour keeps its first verdict.
        verdicts = [
            r for r in verdicts if str(r.get("claim_path") or "") not in repaired_in_scope
        ]
        verdicts.extend(
            r for r in checked if str(r.get("claim_path") or "") in repaired_in_scope
        )
        kept = [s for s in refreshed if str(s["claim_path"]) not in rejected_after]
        outcome.gates.append(
            {
                "gate": "recheck",
                "decision": "independently_verified"
                if not rejected_after
                else "unsupported_withheld",
                "requested_scope": len(scope),
                "rechecked": len(scope & set(by_path)),
                "omitted": sorted(scope - set(by_path)),
                "repaired_verified": [p for p in repaired_paths if p in accepted],
                "withheld_after_repair": sorted(rejected_after),
                "unchanged_first_verdict_kept": unchanged_kept,
                "contradicted_neighbours": sorted(contradicted_neighbours),
                "unchanged_dissent": dissenting_neighbours,
                **({"not_completed": recheck_failure} if recheck_failure else {}),
            }
        )
        if dissenting_neighbours:
            outcome.findings.append(
                {
                    "kind": "verification_dissent",
                    "outcome": "PROCEED",
                    "detail": (
                        "The independent recheck did not support these unchanged items, "
                        "which the first verification supported; they are delivered as "
                        "authored for the doctor's review."
                    ),
                    "paths": dissenting_neighbours,
                    "verdicts": {
                        path: sorted(
                            {
                                str(row.get("verdict") or "")
                                for row in by_path.get(path, [])
                                if str(row.get("verdict") or "") != "SUPPORTED"
                            }
                        )
                        for path in dissenting_neighbours
                    },
                    "subjects": subjects_for(
                        dissenting_neighbours, plan=authored.get("plan") or {}
                    ),
                }
            )
        if rejected_after:
            outcome.findings.append(
                {
                    "kind": "unverified_claims_withheld",
                    "outcome": "PROCEED",
                    "detail": "The independent check did not support these corrected or affected details; they were withheld.",
                    "paths": sorted(rejected_after),
                    "subjects": subjects_for(sorted(rejected_after), plan=authored.get("plan") or {}),
                }
            )
        return kept, verdicts

    async def _withhold_unverified(self, run: _RunState) -> CandidateOutcome | None:
        """The delivered plan is the verified plan: every refused, uncovered or wrong-script leaf leaves the body."""
        authored = run.authored
        by_need = run.by_need
        candidates = run.candidates
        outcome = run.outcome
        refused_content_paths = run.refused_content_paths
        target_language = run.target_language
        verdicts = run.verdicts
        # B2 — WHAT LAYER 3 JUDGED AND WHAT THE PATIENT READS MUST BE THE SAME
        # THING. An exercise no verdict covers has not been verified, whatever
        # the statement list says.
        for row in verdicts:
            verdict = str(row.get("verdict") or "")
            if verdict and verdict != "SUPPORTED":
                codes = ",".join(str(c) for c in (row.get("reason_codes") or [])[:4])
                outcome.withheld_reasons.setdefault(
                    str(row.get("claim_path") or ""),
                    f"verdict:{verdict}" + (f"[{codes}]" if codes else ""),
                )
        outcome.verification_issues = verification_review_items(
            authored.get("plan") or {}, verdicts
        )
        outcome.withheld_paths = list(dict.fromkeys(outcome.withheld_paths))
        uncovered = unverified_plan_content(
            authored.get("plan") or {}, verdicts, require_supported=False
        )
        if uncovered:
            # A LEAF NO VERDICT COVERS IS WITHHELD (C4): pruned below with the
            # refused ones and disclosed, and the doctor decides on the rest.
            # An unanswered claim above may already name the same leaf.
            already = set(outcome.withheld_paths)
            outcome.withheld_paths.extend(p for p in uncovered if p not in already)
            for path in uncovered:
                outcome.withheld_reasons.setdefault(path, "verification:NO_VERDICT")
            outcome.findings.append(
                {
                    "kind": fp.FailureKind.VERIFIER_OMITTED_CLAIM.value,
                    "outcome": "PROCEED",
                    "detail": f"{len(uncovered)} plan leaf/leaves no verdict covers were withheld: {uncovered[:4]}",
                    "paths": list(uncovered),
                    "subjects": subjects_for(list(uncovered), plan=authored.get("plan") or {}),
                }
            )

        # THE DELIVERED PLAN IS THE VERIFIED PLAN. Every leaf verification
        # refused, no verdict covered, or a repair withheld, leaves the body
        # here; a body that then lacks a required section is a technical
        # failure, not a plan (Codex finding 7; C4).
        kernel_started = time.monotonic()
        # What verification took out: a refusal the repair did not fix, or a
        # leaf no verdict covers (C4). Nothing leaves the plan for its script
        # (root 4.3, P6): content leaves only on a verifier verdict or an
        # integrity fault.
        verified_out = (refused_content_paths | set(uncovered)) - set(outcome.repaired_paths)
        # FORCE-MATCH (SPEC-FORCE-MATCH): a registry exercise the verifier found
        # does not serve the need it names (reason code NEED_MISMATCH, last
        # verdict per path) is withheld, never delivered as a doctor draft.
        if by_need:
            plan_now = authored.get("plan") or {}
            registry_paths = {
                path for path, exercise in exercises_of(plan_now)
                if str(exercise.get("exercise_id") or exercise.get("registry_id") or "")
            }
            # The verdict's own reason ("verdict:NOT_APPLICABLE[NEED_MISMATCH]")
            # becomes the server's identity reason; a server identity reason
            # already recorded (unoffered, not offered for the need) stands.
            mismatched = sorted(
                path
                for path in need_mismatch_paths(verdicts) & registry_paths
                if outcome.withheld_reasons.get(path) not in SERVER_WITHHELD_EXERCISE_REASONS
            )
            if mismatched:
                for path in mismatched:
                    outcome.withheld_reasons[path] = REASON_NEED_MISMATCH
                    if path not in outcome.withheld_paths:
                        outcome.withheld_paths.append(path)
                outcome.findings.append({
                    "kind": REGISTRY_EXERCISE_NEED_MISMATCH_WITHHELD,
                    "outcome": "DOCTOR_ATTENTION",
                    "detail": (
                        f"{len(mismatched)} library exercise(s) were judged not to fit the need "
                        "they were chosen for and were withheld from the plan"
                    ),
                    "paths": mismatched,
                    "subjects": subjects_for(mismatched, plan=plan_now),
                })
        # An exercise the server withheld for its identity (an unoffered id,
        # V2-N1; no need it was offered for; no retrieved citation; a need it
        # does not fit) is removed whatever the verifier said of it.
        unoffered_withheld = {
            path
            for path, reason in outcome.withheld_reasons.items()
            if reason in SERVER_WITHHELD_EXERCISE_REASONS
        }
        content_withheld = verified_out | unoffered_withheld
        from .claim_provenance_projection import removed_plan_units

        # Resolve prescription dependencies before constructing any disclosure
        # or actionable proposal. A missing identity also removes its schedule.
        # Keep closure-only rows separate: a genuinely reviewable identity may
        # still be retained below without restoring an independently refused row.
        closed_content = removed_plan_units(authored.get("plan") or {}, content_withheld)
        closure_only_rows = closed_content - content_withheld
        content_withheld = closed_content
        # Absence notices are finalized after draft/proposal decisions, so none
        # can point into a prescription removed by closure.
        # A REGISTRY EXERCISE THE VERIFIER COULD NOT SUPPORT IS DELIVERED AS A
        # DRAFT: its identity and dose are the registry's, its advisory prose
        # is withheld, and the doctor confirms it before approval. A refuted
        # exercise stays withheld (see draftable_exercise_refusals).
        drafts = {
            path: info
            for path, info in draftable_exercise_refusals(
                authored.get("plan") or {},
                {row.exercise_id: row for row in candidates},
                verdicts,
                content_withheld,
                outcome.withheld_reasons,
            ).items()
            if path not in unoffered_withheld
        }
        registry_rows = {row.exercise_id: row for row in candidates}
        for path, info in drafts.items():
            _, phase_index, _, exercise_index = path.split(".")
            exercises = authored["plan"]["phases"][int(phase_index)]["exercises"]
            # The registry's stored instruction stays on the draft: it is the
            # server's text, not the author's, and blanking it made the final
            # bind restore it and report the restoration as a change. Not where
            # the Author declared it untrue for this Patient (REG-2).
            from app.features.plan_generation.application.pipeline.registry_binding import (
                draft_registry_instruction,
            )

            row = registry_rows.get(str(info.get("registry_id") or ""))
            stored = draft_registry_instruction(exercises[int(exercise_index)], row, target_language)
            exercises[int(exercise_index)] = draft_exercise(
                exercises[int(exercise_index)], registry_instruction=stored
            )
            if stored:
                info["withheld_fields"] = [
                    key for key in info.get("withheld_fields") or [] if key != "instructions"
                ]
            reason = outcome.withheld_reasons.pop(path, "")
            if reason.startswith("verdict:"):
                reason = "verify:" + reason[len("verdict:") :].split("[", 1)[0]
            elif reason in ("", "verification:UNSUPPORTED"):
                reason = "verify:" + str(info["verdict"])
            outcome.exercise_drafts[path] = {**info, "reason": reason}
        if drafts:
            content_withheld = content_withheld - set(drafts)
            outcome.withheld_paths = [p for p in outcome.withheld_paths if p not in drafts]
            outcome.availability_notices = [
                row
                for row in outcome.availability_notices
                if not (row.get("kind") == "content_withheld" and row.get("path") in drafts)
            ]
            outcome.findings.append(
                {
                    "kind": "exercise_awaiting_doctor",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(drafts)} registry exercise(s) were not independently supported as "
                        "written; their dose and identity are the registry's, the author's "
                        "advisory text was withheld, and the doctor must confirm each before approval: "
                        + ", ".join(f"{p} ({outcome.exercise_drafts[p]['reason']})" for p in sorted(drafts))
                    ),
                    "paths": sorted(drafts),
                    "subjects": subjects_for(sorted(drafts), plan=authored.get("plan") or {}),
                }
            )
        run.closure_only_rows = closure_only_rows
        run.content_withheld = content_withheld
        run.kernel_started = kernel_started
        run.removed_plan_units = removed_plan_units
        return None

    @staticmethod
    def _retain_case_medicines(
        run: _RunState, outcome: CandidateOutcome, *, verdicts: list[dict[str, Any]], hard_paths: set[str],
        plan_leaf: Any, content_withheld: set[str], closure_only_rows: Any,
    ) -> tuple[dict[str, Any], set[str]]:
        """The case's current medicines a verification doubt would remove are delivered as recorded (MED-1).

        Returns (retained medicines by path, content_withheld without those paths).
        """
        from .case_medicines import MEDICATION_AWAITING_DOCTOR, retained_case_medicines

        authored = run.authored
        # A MEDICINE THE CASE DOCUMENTS AS CURRENT IS NEVER REMOVED BY A
        # VERIFICATION DOUBT (MED-1, staging 8b29f360: Tapentadol, every field
        # SUPPORTED by fact-28, deleted for INSUFFICIENT_INFORMATION on its
        # course status, because the unsigned staging policy turned the
        # proposal rescue below off). Under every policy it is delivered as
        # recorded and flagged for the doctor; only a contradiction or an
        # identity fault removes it (case_medicines.py).
        case_medicines = retained_case_medicines(
            plan=authored.get("plan") or {}, verdicts=verdicts, statements=run.kept,
            assessment=run.assessment, content_withheld=content_withheld,
            hard_paths=hard_paths, plan_leaf=plan_leaf,
        )
        if case_medicines:
            paths = set(case_medicines)
            rows = sorted({".".join(path.split(".")[:2]) for path in paths})
            content_withheld = content_withheld - (paths | {row for row in closure_only_rows if row + ".medication" in paths})
            outcome.withheld_paths = [p for p in outcome.withheld_paths if p not in paths]
            for path in paths:
                outcome.withheld_reasons.pop(path, None)
                outcome.safety_awaiting_doctor.pop(path, None)
            outcome.availability_notices = [r for r in outcome.availability_notices
                if not (r.get("kind") == "content_withheld" and r.get("path") in paths)]
            outcome.findings.insert(0, {
                "kind": MEDICATION_AWAITING_DOCTOR, "outcome": "PROCEED",
                # A missing detail of the patient's own record is an editable
                # field, not a patient-safety decision (minimum safety layer).
                "decision_class": "editable_field",
                "detail": ("These current medicines are documented in the case; verification could not "
                           "confirm part of the record, so each is delivered as recorded for the doctor "
                           "to confirm or edit: " + ", ".join(sorted(paths))),
                "paths": rows,
                "review_paths": sorted(paths),
                "fact_ids": {row: sorted({fact for path, info in case_medicines.items()
                                          if path == row or path.startswith(row + ".")
                                          for fact in info["fact_ids"]}) for row in rows},
                "subjects": subjects_for(rows, plan=authored.get("plan") or {}),
            })
        return case_medicines, content_withheld

    async def _settle_doctor_items(self, run: _RunState) -> CandidateOutcome | None:
        """The timeline, scheduling fields, proposals and dependent rows the doctor confirms instead of losing them."""
        authored = run.authored
        authored_safety = run.authored_safety
        closure_only_rows = run.closure_only_rows
        content_withheld = run.content_withheld
        derived_timeline_inputs = run.derived_timeline_inputs
        outcome = run.outcome
        removed_plan_units = run.removed_plan_units
        verdicts = run.verdicts
        withheld = run.withheld
        # THE TIMELINE IS NEVER PRUNED; IT IS CONFIRMED. A refused, unrepaired
        # or unanswered `plan_metadata.total_duration_weeks` (or a phase span
        # withheld for its script) used to be blanked, which left phase 1
        # with no length the schedule could read and failed the job
        # (thirteen staging jobs, "states no length", by 2026-09-29). The
        # authored value is delivered with the derived day counts, the record
        # says the verifier did not accept it, and approval refuses until the
        # doctor confirms or edits the length (approval_use_case).
        #
        # DERIVED ONCE, PASSED DOWN (HX F-G14). The timeline was derived before
        # verification and nothing since may change what it reads: the length
        # and every phase span leave the repair set (`_scope_repair`). Deriving
        # it again here read the first derivation's own output as authored, so
        # a single phase whose authored length disagreed with the total lost
        # that record (OM-78) and the timeline read VERIFIED. It is derived
        # again only when its inputs did change.
        if timeline_inputs(authored.get("plan")) != derived_timeline_inputs:
            authored["plan"], outcome.timeline = derive_timeline(authored.get("plan"))
        timeline_withheld = {
            path for path in content_withheld if path in set(outcome.timeline.get("paths") or [])
        }
        timeline_reasons: dict[str, str] = {}
        for path in sorted(timeline_withheld):
            reason = outcome.withheld_reasons.pop(path, "verification:REFUSED")
            # `verdict:KIND[codes]` is the record's spelling; the doctor-facing
            # state names the kind only. A refusal recorded generically
            # ("verification:UNSUPPORTED") is named by the verifier's own
            # last verdict on the claim.
            if reason.startswith("verdict:"):
                reason = "verify:" + reason[len("verdict:") :].split("[", 1)[0]
            elif reason == "verification:UNSUPPORTED":
                refused = [
                    str(row.get("verdict") or "")
                    for row in verdicts
                    if str(row.get("claim_path") or "") == path
                    and str(row.get("verdict") or "") not in {"", "SUPPORTED"}
                ]
                if refused:
                    reason = "verify:" + refused[-1]
            timeline_reasons[path] = reason
        # An author that proposed the length WITHOUT a source (support_state
        # UNSUPPORTED, as the prompt asks) has said the doctor must confirm
        # it, whatever the verifier made of the number (job f877d26c recorded
        # it as admission:AUTHOR_WITHHELD and the timeline as VERIFIED).
        if outcome.withheld_reasons.get(TIMELINE_CLAIM_PATH) == "admission:AUTHOR_WITHHELD":
            outcome.withheld_reasons.pop(TIMELINE_CLAIM_PATH, None)
            timeline_reasons.setdefault(TIMELINE_CLAIM_PATH, "author:UNSUPPORTED")
            timeline_withheld.add(TIMELINE_CLAIM_PATH)
        content_withheld = content_withheld - timeline_withheld
        # SCHEDULING FIELDS THE VERIFIER DID NOT ACCEPT GO TO THE DOCTOR (C.6-1).
        # start_date and reward_day are withheld to their entity defaults: a
        # null start date is an unscheduled draft approval refuses until the
        # doctor sets it, an empty reward day is "no fixed rest day". The
        # discharge cap is a required integer with no neutral value, so the
        # authored cap is delivered, named unverified, for the doctor to
        # confirm; withholding it failed the whole job.
        scheduling_refused = sorted(p for p in content_withheld if p in PLAN_FIELD_SEMANTICS)
        if scheduling_refused:
            kept_cap = _CAP_DELIVERED_UNVERIFIED & set(scheduling_refused)
            content_withheld = content_withheld - kept_cap
            outcome.withheld_paths = [p for p in outcome.withheld_paths if p not in kept_cap]
            for path in kept_cap:
                # Delivered as authored, so it is GATED like the programme length
                # it bounds: the timeline record names it and approval waits for
                # the doctor (TIMELINE_UNCONFIRMED). A finding alone did not hold
                # approval (independent audit, Fable D5).
                timeline_reasons[path] = outcome.withheld_reasons.pop(path, None) or "verification:REFUSED"
                if path not in (outcome.timeline.get("paths") or []):
                    outcome.timeline.setdefault("paths", []).append(path)
            outcome.findings.append(
                {
                    "kind": "scheduling_awaiting_doctor",
                    "outcome": "DOCTOR_ATTENTION",
                    "detail": (
                        "the verifier did not accept these scheduling fields; the start date and "
                        "rest day are left for the doctor to set, the discharge cap is delivered "
                        f"as authored and unverified: {scheduling_refused}"
                    ),
                    "paths": scheduling_refused,
                    "subjects": subjects_for(scheduling_refused, plan=authored.get("plan") or {}),
                    "delivered_unverified": sorted(kept_cap),
                }
            )
        outcome.withheld_paths = [p for p in outcome.withheld_paths if p not in timeline_withheld]
        outcome.availability_notices = [
            row
            for row in outcome.availability_notices
            if not (row.get("kind") == "content_withheld" and row.get("path") in timeline_withheld)
        ]
        outcome.timeline["reasons"] = timeline_reasons
        for problem in outcome.timeline.get("problems") or []:
            outcome.timeline["reasons"].setdefault(TIMELINE_CLAIM_PATH, f"structure:{problem}")
        outcome.timeline["state"] = "AWAITING_DOCTOR" if outcome.timeline["reasons"] else "VERIFIED"
        if outcome.timeline["state"] == "AWAITING_DOCTOR":
            outcome.findings.append(
                {
                    "kind": "timeline_awaiting_doctor",
                    "outcome": "PROCEED",
                    "claim_path": TIMELINE_CLAIM_PATH,
                    "detail": (
                        "the programme length was not independently verified ("
                        + "; ".join(f"{p}: {r}" for p, r in outcome.timeline["reasons"].items())
                        + "); the authored length is delivered and must be confirmed by the "
                        "doctor before approval"
                    ),
                    "paths": list(outcome.timeline.get("paths") or []),
                    "subjects": subjects_for(
                        [TIMELINE_CLAIM_PATH], plan=authored.get("plan") or {}
                    ),
                }
            )
        for path in sorted(content_withheld):
            if not is_safety_leaf(path):
                continue
            proposed = plan_leaf(authored_safety, path)
            if proposed in (None, "", [], {}):
                continue
            outcome.safety_awaiting_doctor[path] = {
                "authored": proposed,
                "reason": outcome.withheld_reasons.get(path) or "withheld",
                "verified": False,
            }
        # Multiple statements/verdicts may refer to one leaf. A first soft
        # refusal must never hide a second hard refusal: a contradiction, an
        # integrity code a model paired with a soft verdict (SOURCE_ID_NOT_RETRIEVED,
        # produced by _verify for a source outside the pack) or an admission
        # refusal (case_medicines.hard_refusal_paths).
        from .case_medicines import SOFT_VERDICTS, hard_refusal_paths

        hard_paths = hard_refusal_paths(verdicts, admission_withheld=withheld or ())
        case_medicines, content_withheld = self._retain_case_medicines(
            run, outcome, verdicts=verdicts, hard_paths=hard_paths, plan_leaf=plan_leaf,
            content_withheld=content_withheld, closure_only_rows=closure_only_rows,
        )
        # Evidence and population-fit refusals remain explicit Doctor proposals
        # under the clinician-draft policy. The real RU/UZ canonical cases lost
        # their only exercise because NOT_APPLICABLE was treated as an integrity
        # error even when the verifier requested applicability review. Preserve
        # the actual refusal, never relabel it as support. Contradictions,
        # identity faults and wrong-script content retain refusal behavior.
        doctor_proposals = {}
        if self._execution.doctor_proposals:
            reviewable_verdicts = SOFT_VERDICTS

            def has_hard_refusal(path: str) -> bool:
                # A subtree proposal cannot restore a refused descendant, and
                # a child cannot be delivered beneath a refused ancestor.
                # Dotted boundaries distinguish exercise 1 from exercise 10.
                return any(
                    path == hard or path.startswith(hard + ".") or hard.startswith(path + ".")
                    for hard in hard_paths
                )

            for row in verdicts:
                path = str(row.get("claim_path") or "")
                codes = set(row.get("reason_codes") or [])
                reason = outcome.withheld_reasons.get(path, "")
                if (path in content_withheld and not has_hard_refusal(path)
                    and row.get("verdict") in reviewable_verdicts
                    and (not reason.startswith("admission:") or reason == "admission:AUTHOR_WITHHELD")
                    and "CONTRADICTS" not in reason
                    and plan_leaf(authored.get("plan") or {}, path) not in (None, "", [], {})):
                    previous = doctor_proposals.get(path, {})
                    all_verdicts = set(previous.get("verdicts") or []) | {str(row.get("verdict"))}
                    doctor_proposals[path] = {
                        "verified": False, "verdict": row.get("verdict"),
                        "verdicts": sorted(all_verdicts),
                        "reason_codes": sorted(set(previous.get("reason_codes") or []) | codes),
                        "admission_reason": reason if reason.startswith("admission:") else None,
                    }
            # A soft verdict on a row or a sibling cannot restore a prescription
            # whose identity is still absent. A soft identity can be retained
            # only when it has its own genuine proposal and no hard refusal.
            unavailable_identity_rows = {
                path.rsplit(".", 1)[0] for path in content_withheld
                if re.fullmatch(r"medication_schedule\.\d+\.medication", path)
                and path not in doctor_proposals
            }
            doctor_proposals = {
                path: proposal for path, proposal in doctor_proposals.items()
                if not any(path == row or path.startswith(row + ".")
                           for row in unavailable_identity_rows)
            }
            restored_closure_rows = {
                row for row in closure_only_rows
                if row + ".medication" in doctor_proposals
            }
            content_withheld -= restored_closure_rows
            if doctor_proposals:
                paths = set(doctor_proposals)
                content_withheld -= paths
                outcome.withheld_paths = [p for p in outcome.withheld_paths if p not in paths]
                for path in paths:
                    outcome.withheld_reasons.pop(path, None)
                    outcome.safety_awaiting_doctor.pop(path, None)
                outcome.availability_notices = [r for r in outcome.availability_notices
                    if not (r.get("kind") == "content_withheld" and r.get("path") in paths)]
                outcome.findings.insert(0, {
                    "kind": "clinical_proposal_awaiting_doctor", "outcome": "PROCEED",
                    "detail": "These clinical proposals were not accepted by verification and require explicit Doctor review before Patient delivery.",
                    "review_requirements": [],
                    "paths": sorted(paths),
                    "subjects": subjects_for(sorted(paths), plan=authored.get("plan") or {}),
                })
        # The retained medicines are review records like any proposal: the
        # artifact carries each at its delivered address (_account_run).
        doctor_proposals.update(case_medicines)
        # Proposal decisions may release an identity; every remaining deletion
        # must be a fixed point of the same closure pruning/provenance use.
        content_withheld = removed_plan_units(authored.get("plan") or {}, content_withheld)
        dependent_rows = {
            path.rsplit(".", 1)[0] for path in content_withheld
            if re.fullmatch(r"medication_schedule\.\d+\.medication", path)
        }
        if dependent_rows:
            outcome.withheld_paths.extend(sorted(dependent_rows - set(outcome.withheld_paths)))
            for path in dependent_rows:
                outcome.withheld_reasons[path] = "closure:IDENTITY_WITHHELD"
            outcome.findings.insert(0, {
                "kind": "medication_identity_withheld", "outcome": "PROCEED",
                "dependency_closure": True,
                "detail": "The entire medication record, including its dose and schedule, was removed because its identity was withheld.",
                "paths": sorted(dependent_rows),
                "subjects": subjects_for(sorted(dependent_rows), plan=authored.get("plan") or {}),
            })
        outcome.availability_notices.extend(
            {"kind": "content_withheld", "path": path} for path in sorted(content_withheld)
        )
        # All retained drafts (including timeline/exercise drafts under older
        # policies) need findings consistent with the final content decision.
        # Their dedicated Doctor-review findings remain; a historical pruning
        # decision must not falsely say their delivered content is absent.
        from .content_authority import reconcile_withholding_findings

        outcome.findings = reconcile_withholding_findings(
            outcome.findings, content_withheld=content_withheld, withheld_paths=outcome.withheld_paths,
        )
        run.content_withheld = content_withheld
        run.doctor_proposals = doctor_proposals
        return None

    async def _prune_and_grade(self, run: _RunState) -> CandidateOutcome | None:
        """Prune the withheld content and grade the deliverable by the domain; every removed unit is named."""
        authored = run.authored
        candidates = run.candidates
        content_withheld = run.content_withheld
        outcome = run.outcome
        started = run.started
        target_language = run.target_language
        unsourced_progression = run.unsourced_progression
        verdicts = run.verdicts
        # NOTHING LEAVES THE PLAN UNSAID. Every road above that removes a
        # refused leaf is meant to name it in a finding, but the roads differ:
        # a leaf refused without a repair instruction while the repair ran for
        # others reached the doctor only as an availability notice. The final
        # content decision is the one place every road meets, so a removed
        # unit no finding names gets one here, worded as what it is.
        named = {str(p) for finding in outcome.findings for p in (finding.get("paths") or [])}
        unnamed = sorted(path for path in content_withheld if path not in named)
        if unnamed:
            outcome.withheld_paths.extend(p for p in unnamed if p not in set(outcome.withheld_paths))
            outcome.findings.append(
                {
                    "kind": "unverified_claims_withheld",
                    "outcome": "PROCEED",
                    "detail": "These claims were not supported by verification and were withheld from the plan.",
                    "paths": unnamed,
                    "subjects": subjects_for(unnamed, plan=authored.get("plan") or {}),
                }
            )
        pruned = prune_plan(
            authored.get("plan") or {},
            content_withheld,
        )
        self._disclose_undelivered_decisions(outcome, authored.get("plan") or {}, run.by_need, content_withheld)
        # A DELIVERED EXERCISE WITH NO AMOUNT OR NO CADENCE IS A QUESTION ON
        # THAT EXERCISE (PL-4, CAD), named per exercise with what is missing,
        # for the doctor to state the dose or remove the exercise before
        # approval; a cadence label without a cadence is not delivered.
        if emptied_labels := drop_cadence_labels(pruned):
            outcome.gates.append({"gate": CADENCE_LABEL_GATE, "decision": "applied", "paths": emptied_labels})
        outcome.findings.extend(dose_awaiting_findings(authored.get("plan") or {}, content_withheld, subjects_for))
        # An unchanged continuation VERIFY let through is the doctor's question (4.4).
        from app.features.plan_generation.domain.phase_continuity import repeat_findings

        outcome.findings.extend(repeat_findings(authored.get("plan") or {}, content_withheld, verdicts, subjects_for))
        # THE RECORD SAYS WHAT LEFT THE PLAN (ledger DB-3). withheld_paths
        # also carries author sentences the author itself marked UNSUPPORTED
        # (admission:AUTHOR_WITHHELD) at plan paths whose item was delivered on
        # its own verdict (26765d4e, 8920ff70, 2104499e), and the job record
        # said "withheld" with nothing telling them apart. The job record now
        # names them (withheld_statement_paths) beside withheld_paths.
        withheld_statements = sorted(set(outcome.withheld_paths) - content_withheld)
        outcome.withheld_statement_paths = withheld_statements
        outcome.gates.append(
            {
                "gate": "content_authority",
                "decision": "applied",
                "withheld_content_paths": sorted(content_withheld),
                "withheld_statement_paths": withheld_statements,
            }
        )
        # Sections the verifier emptied are the doctor's to write; everything
        # else about the body is still a hard contract.
        emptied_for_doctor = sorted(
            section for section in DOCTOR_COMPLETABLE_SECTIONS if not (pruned.get(section) or "")
        )
        problems = validate_plan_body(pruned, doctor_completable=True)
        # A PHASE VERIFICATION EMPTIED IS THE DOCTOR'S TO COMPLETE (ledger
        # HX L-06): its refused exercises are withheld and named above; the
        # phase is delivered with no exercise and approval waits for one.
        emptied_phases = [
            f"phases.{index}.exercises"
            for index, phase in enumerate(pruned.get("phases") or [])
            if isinstance(phase, dict) and not (phase.get("exercises") or [])
        ]
        delivered_phases = [p for p in pruned.get("phases") or [] if isinstance(p, dict)]
        unsourced_delivered = sorted(
            path
            for path in unsourced_progression
            if int(path.split(".")[1]) < len(delivered_phases)
            and str(delivered_phases[int(path.split(".")[1])].get("progression_criteria") or "").strip()
        )
        if unsourced_delivered and not problems:
            outcome.findings.append(
                {
                    "kind": "progression_criteria_unsourced",
                    "outcome": "PROCEED",
                    "detail": (
                        "no admitted statement cites a source for "
                        + ", ".join(unsourced_delivered)
                        + "; the criteria are delivered as written and marked unsourced"
                    ),
                    "paths": unsourced_delivered,
                    "subjects": subjects_for(unsourced_delivered, plan=authored.get("plan") or {}),
                }
            )
        if emptied_phases and not problems:
            outcome.findings.append(
                {
                    "kind": "phase_exercises_awaiting_doctor",
                    "outcome": "PROCEED",
                    "detail": (
                        "verification did not support any exercise of "
                        + ", ".join(emptied_phases)
                        + "; the phase is delivered without exercises and the doctor must "
                        "add at least one before approval"
                    ),
                    "paths": emptied_phases,
                    "subjects": subjects_for(
                        [path.rsplit(".", 1)[0] for path in emptied_phases],
                        plan=authored.get("plan") or {},
                    ),
                }
            )
        if emptied_for_doctor and not problems:
            outcome.findings.append(
                {
                    "kind": "safety_section_awaiting_doctor",
                    "outcome": "PROCEED",
                    "detail": (
                        "verification did not support the authored content of "
                        + ", ".join(emptied_for_doctor)
                        + "; the section is delivered empty and must be written before approval"
                    ),
                    "paths": emptied_for_doctor,
                    "subjects": subjects_for(emptied_for_doctor, plan=authored.get("plan") or {}),
                }
            )
        if problems:
            # ONE DELIVERY PATH (R-W7-1). Everything verification withheld is a
            # doctor's question on this path (DOCTOR_WRITTEN_PHASE_FIELDS,
            # DOCTOR_COMPLETABLE_SECTIONS); a problem left here is a contract
            # fault no withholding explains, a typed stop. The d18 "verified
            # remainder" was a second delivery mechanism that rebuilt the plan
            # with its media, exercise drafts, medicines, verdicts and doctor
            # proposals set empty; it is retired.
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.CLAIM_UNVERIFIED,
                    "the plan is incomplete once refused content is removed: "
                    + "; ".join(problems[:4]),
                ),
                started,
            )

        # Recheck the exact deliverable after pruning/repair. The author wire
        # contract is checked before verification, but later transformations
        # must not turn a typed dose into prose or otherwise emit invalid JSON.
        # Keep an established clinical HOLD as the first cause; a malformed
        # otherwise-deliverable body is a technical contract failure, with no
        # further provider dispatch and no signed artifact.
        # THE DELIVERABLE IS GRADED BY THE DOMAIN, NOT BY THE AUTHOR'S WIRE
        # CONTRACT. The wire schema is what the AUTHOR must satisfy, and it
        # rightly demands at least one safety alert; the pruned body is the
        # server's deliverable, from which verification may legitimately have
        # removed content. Grading the deliverable with the author's schema
        # turned a doctor-completable gap into "final plan body violates its
        # structured output contract" and lost the whole plan. The entity below
        # is the contract everything downstream actually reads.
        try:
            GeneratedPlan.model_validate(pruned)
            deliverable_problems: list[str] = []
        except PydanticValidationError as exc:
            deliverable_problems = [
                ".".join(str(part) for part in (error.get("loc") or ()))
                + ": "
                + str(error.get("msg", ""))[:80]
                for error in exc.errors()[:6]
            ]
        if outcome.disposition == "PROCEED" and deliverable_problems:
            # OBS-STOP: the operator sees WHICH fields, never their values or the validator's words.
            logger.warning(
                "technical_stop site=deliverable_domain_contract fields=%s",
                sorted({problem.split(":", 1)[0] for problem in deliverable_problems}),
            )
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    "the delivered plan body does not satisfy the domain contract: "
                    + "; ".join(deliverable_problems),
                ),
                started,
            )

        # A WORD IS WRITTEN IN ONE SCRIPT. Three of forty plans on the deployed
        # system carried a token containing both — "билaкни" with one Latin 'a'
        # among six Cyrillic letters (job 921a7356), "амaliy" broken in half
        # (job 57d5ffa5). The bytes are not the letters they look like, so a
        # doctor reads nonsense and no search or exact match will ever find
        # them.
        #
        # Only the unambiguous case is folded: every Latin character in the
        # token is a homoglyph of a Cyrillic letter and the token is already
        # Cyrillic, so the result is the word the author wrote and the claim the
        # verifier adjudicated is unchanged — identical glyphs, corrected
        # codepoints, the same correction in kind as the NFKC quote folding
        # above. A word needing transliteration is left alone and reported.
        pruned, homoglyph_repairs = repair_plan_homoglyphs(pruned)
        # A SECTION THAT ENDED UP EMPTY IS EXPLAINED OR IT IS DISCLOSED AS
        # UNEXPLAINED. Job 28bcc48c delivered two empty clinical sections with
        # nothing anywhere saying why, beside an empty `reassessment` that
        # verification had withheld for a recorded reason. On the screen all
        # three read the same: blank.
        silent = undisclosed_empty_sections(pruned, outcome.withheld_paths)
        if silent:
            outcome.availability_notices.extend(
                {"kind": "section_not_stated", "path": name} for name in silent
            )
            outcome.findings.append(
                {
                    "kind": "undisclosed_empty_sections",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(silent)} clinical section(s) are empty with no withhold or "
                        f"omission explaining them: {silent[:6]}"
                    ),
                    "paths": list(silent),
                    "subjects": subjects_for(list(silent), plan=pruned),
                }
            )
        if homoglyph_repairs:
            outcome.findings.append(
                {
                    "kind": "mixed_script_words_repaired",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(homoglyph_repairs)} word(s) mixed Cyrillic and Latin letters and were "
                        f"folded to one script: {homoglyph_repairs[:6]}"
                    ),
                }
            )

        # AN AUTHORED EXERCISE ANSWERS TO THE OFFERED POOL (RG-3). Each one in
        # the delivered body is compared with the rows the author was offered
        # (registry data only); a missing gap reason, an offered row carrying
        # most of its name, or a missing dose becomes the doctor's decision.
        # Nothing is removed and nothing is relabelled as registry content.
        for review in registry_gap_review(pruned, candidates):
            outcome.findings.append(
                {
                    "kind": REGISTRY_GAP_FINDING_KIND,
                    "outcome": "DOCTOR_ATTENTION",
                    "detail": (
                        "an AI-authored exercise needs the doctor's decision: "
                        + ", ".join(review["problems"])
                        + (
                            f"; similar offered registry rows {review['similar_registry_ids']}"
                            if review["similar_registry_ids"] else ""
                        )
                    ),
                    "paths": [review["path"]],
                    "problems": list(review["problems"]),
                    "similar_registry_ids": list(review["similar_registry_ids"]),
                    "similar_registry_names": [
                        registry_display_name(row, target_language) or row.canonical_name
                        for row in review["_similar_rows"]
                    ],
                    # C8: the reviewed library names in every language, chosen at read for the reader.
                    "similar_registry_names_by_language": {
                        lang: [name for name in (registry_display_name(row, lang) for row in review["_similar_rows"]) if name]
                        for lang in ("en", "ru", "uz", "uz-cyrl")
                    },
                    "author_gap_reason": review["author_gap_reason"],
                    "subjects": subjects_for([review["path"]], plan=pruned),
                }
            )
        run.pruned = pruned
        return None

    async def _bind_demonstrations(self, run: _RunState) -> CandidateOutcome | None:
        """Bind registry media after the clinical content is settled; a held run produces no deliverable."""
        candidates = run.candidates
        outcome = run.outcome
        pruned = run.pruned
        report = run.report
        started = run.started
        target_language = run.target_language
        # The server binds media, from the registry, after the clinical content
        # is settled. Selection has already happened and cannot be influenced.
        await report("bind_demonstrations")
        registry_rows = {row.exercise_id: row for row in candidates}
        try:
            plan_body, media_bindings, rebound_names = bind_media(pruned, registry_rows, target_language)
        except RegistryTranslationUnavailable as exc:
            return self._stop(
                outcome, fp.decide(fp.FailureKind.REGISTRY_BINDING_MISSING, str(exc)), started
            )
        # A REVIEWED REGISTRY VIDEO REACHES THE PLAN ONLY THROUGH THE SERVER'S
        # ADMISSION (P3 native gateway root). The first bind settles every
        # exercise's final clinical content; the server admits exactly those
        # exercises' reviewed demonstrations under the actual worker claim and
        # current source rights, and the second bind attaches only what it
        # admitted, as a managed preview. Optional media never stops the plan:
        # a failed admission leaves each exercise with its explicit reason.
        if self._media_admission is not None and native_media_requests(plan_body, registry_rows):
            try:
                managed = await self._media_admission(plan_body, registry_rows)
            except Exception:
                logger.exception("native_media_admission_failed")
                managed = {}
            plan_body, media_bindings, rebound_names = bind_media(
                pruned, registry_rows, target_language, managed_media=managed or {}
            )
        await self._resolve_media_gaps(
            outcome, plan_body, media_bindings, registry_rows,
            getattr(run, "media_gap_queries", None) or {}, run.known_identifiers,
        )
        outcome.media_bindings = media_bindings
        # State what the server rewrote rather than silently changing
        # clinical-facing text.
        if rebound_names:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.REGISTRY_BINDING_MISSING,
                    "Canonical clinical text changed after independent verification.",
                ),
                started,
            )
        # UNKNOWN IS NEVER "NONE" (audit 2026-10-06, P6): each delivered registry
        # exercise whose row never recorded its contraindications or precautions
        # is named for the doctor, in the plan's language, per exercise.
        # One builder (registry_binding.unrecorded_safety_findings) for this
        # finding's shape; the published contract scenarios use it too.
        outcome.findings.extend(
            unrecorded_safety_findings(
                plan_body, {row.exercise_id: row for row in candidates}, assessment=run.assessment
            )
        )
        # REG-1: an other-condition fallback row the plan delivers is named for the doctor.
        outcome.findings.extend(other_condition_exercise_findings(plan_body, run.by_need or []))

        # Check final exercise identity and media after server binding. Canonical
        # and independently verified external exercises share the same review
        # boundary; an external exercise never creates a canonical registry row.
        binding_problems = registry_binding_problems(plan_body)
        if any(f.get("kind") == "phase_exercises_awaiting_doctor" for f in outcome.findings):
            # Every phase verification emptied is already a doctor-action
            # finding and approval refuses a phase without an exercise; an
            # emptied plan is the doctor's to complete, not a failed run
            # (ledger HX L-06). The author could not have written it empty:
            # the wire and the pre-verification check both refuse that.
            binding_problems = [p for p in binding_problems if p != "the plan prescribes no exercise"]
        if binding_problems and outcome.disposition == "PROCEED":
            return self._stop(
                outcome,
                fp.decide(fp.FailureKind.REGISTRY_BINDING_MISSING, "; ".join(binding_problems[:4])),
                started,
            )

        # B1 — A HELD RUN MUST NOT PRODUCE A DELIVERABLE.
        #
        # Every branch above that holds — a contradicted claim, an unsupported
        # one, a repair that answered nothing — set the disposition and then
        # fell through to build a full signed artifact anyway. `may_deliver`
        # was never shown the disposition, so a plan whose every claim the
        # adjudicator CONTRADICTED could be approved and delivered. The
        # module's own rule that a held artifact is never deliverable was
        # written down and not implemented.
        #
        # Two changes, because one of them is not enough on its own: a run that
        # did not proceed returns its findings and NO artifact, and the artifact
        # that does exist states its own disposition so nothing downstream has
        # to be told separately.
        if outcome.disposition != "PROCEED":
            outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome
        run.media_bindings = media_bindings
        run.plan_body = plan_body
        return None

    async def _account_run(self, run: _RunState) -> CandidateOutcome | None:
        """Routing, context trim, medicines and coverage of this run, read from what actually ran."""
        assessment = run.assessment
        author_constraints_by_path = run.author_constraints_by_path
        authored = run.authored
        content_withheld = run.content_withheld
        doctor_proposals = run.doctor_proposals
        kept = run.kept
        outcome = run.outcome
        plan_body = run.plan_body
        started = run.started
        statements = run.statements
        target_language = run.target_language
        verdicts = run.verdicts
        # WHICH MODEL SERVED WHICH LAYER, from the calls themselves. Nothing
        # stated this before: `routing` was {} on every job and the audit of
        # 2026-09-06 had to derive the assess model from its cost arithmetic.
        routing = routing_summary(outcome)
        outcome.routing_meta = routing
        # Read where layer 3 has actually run. Assigned earlier in `run` - which
        # is where it was - both of these were empty on every job: the routing
        # had no calls to summarise yet and the trim had not been computed.
        outcome.context_trim = dict(getattr(self, "_context_trim", {}) or {})

        # Required source disclosures are not optional/prunable clinical leaves.
        # A translation the verifier did not support is delivered as the
        # server's own source sentence, named for the doctor to confirm
        # (job a4925737 was verified 57/58 and died over one absence
        # sentence). Only a broken contract - a source missing, duplicated or
        # altered among the claims - still stops the run.
        try:
            outcome.disclosure_provenance, unverified_disclosures = disclosures_for_delivery(
                assessment, kept, verdicts, outcome.withheld_paths
            )
            outcome.safety_review = localized_safety_review(
                outcome.safety_review, outcome.disclosure_provenance, target_language
            )
        except ValueError as exc:
            return self._stop(
                outcome, fp.decide(fp.FailureKind.CLAIM_UNVERIFIED, str(exc)), started
            )
        if unverified_disclosures:
            outcome.findings.append(
                {
                    "kind": "disclosure_awaiting_doctor",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(unverified_disclosures)} required disclosure(s) were not "
                        "independently verified in the plan's language; the server's own "
                        "statement of the missing fact is delivered instead and must be "
                        "confirmed by the doctor before approval"
                    ),
                    "paths": list(unverified_disclosures),
                    "subjects": subjects_for(
                        list(unverified_disclosures), plan=authored.get("plan") or {}
                    ),
                }
            )
        outcome.disclosed_absences = [
            row["text"]
            for row in outcome.disclosure_provenance
            if row["source_kind"] == "assessment_missing_fact"
        ]

        from .claim_provenance_projection import _delivered_paths, project_claim_provenance

        # Verification addresses the authored artifact. Pruning compacts lists,
        # so actionable proposal addresses must be projected onto the delivered
        # body, while refusal/finding identities retain their original subject.
        delivered_paths = _delivered_paths(authored.get("plan") or {}, content_withheld)
        if self._execution.doctor_proposals:
            for path, constraints in author_constraints_by_path.items():
                # This loop adds a review requirement to content that already
                # survived independent verification. It never restores refused
                # content. An author's rejected citation still cannot erase a
                # requirement on that surviving body.
                if path not in delivered_paths:
                    continue
                if plan_leaf(plan_body, delivered_paths[path]) in (None, "", [], {}):
                    continue
                # The verifier schema has no structured resolution of the
                # author's missing parameters. Supporting a conditional task
                # does not resolve those outstanding Doctor decisions.
                proposal = dict(doctor_proposals.get(path) or {})
                checks = [row for row in verdicts if row.get("claim_path") == path]
                proposal.setdefault("verdict", str(checks[0].get("verdict")) if checks else "NO_VERDICT")
                proposal.setdefault("verdicts", sorted({str(row.get("verdict")) for row in checks}))
                proposal.setdefault("admission_reason", outcome.withheld_reasons.get(path))
                proposal["verified"] = False
                proposal["authored_constraints"] = constraints
                proposal["reason_codes"] = sorted(
                    set(proposal.get("reason_codes") or [])
                    | {str(code) for row in checks for code in (row.get("reason_codes") or [])}
                    | {"AUTHOR_CONSTRAINTS_UNRESOLVED"}
                )
                doctor_proposals[path] = proposal
                pending = list(dict.fromkeys(
                    str(text).strip()
                    for constraint in constraints
                    for text in [*(constraint.get("missing_support") or []),
                                 constraint.get("clarification_request")]
                    if str(text or "").strip()
                ))
                outcome.findings.insert(0, {
                    "kind": "clinical_proposal_awaiting_doctor", "outcome": "PROCEED",
                    "detail": "The author left these requirements unresolved: "
                              + "; ".join(pending or ["Clinical support requires Doctor confirmation."])
                              + " Doctor review is required before Patient delivery.",
                    "review_requirements": pending,
                    "paths": [path],
                    "subjects": subjects_for([path], plan=authored.get("plan") or {}),
                })
        delivered_proposals = {
            delivered_paths[path]: {**proposal, "original_path": path}
            for path, proposal in doctor_proposals.items()
            if path in delivered_paths
        }
        for finding in outcome.findings:
            if finding.get("kind") == "clinical_proposal_awaiting_doctor":
                finding["delivered_paths"] = {
                    path: delivered_paths[path]
                    for path in finding.get("paths", [])
                    if path in doctor_proposals and path in delivered_paths
                }
            elif finding.get("kind") in ("medication_awaiting_doctor", "exercise_awaiting_doctor"):
                # A retained medicine or drafted exercise is named at the row the
                # doctor reads, after an earlier removed row compacted the list.
                finding["delivered_paths"] = {
                    path: delivered_paths[path] for path in finding.get("paths", []) if path in delivered_paths
                }

        self._account_case_medicines(
            run, outcome, assessment=assessment, authored=authored, verdicts=verdicts,
            statements=[*kept, *statements], delivered_paths=delivered_paths,
        )
        # F10-1 (Fable audit 10): an exercise draft is a doctor item like a proposal,
        # keyed by the delivered path the doctor reads and confirms; approval's
        # draft gate reads these keys, so an authored key after a removed
        # exercise left the draft unconfirmable and ungated.
        outcome.exercise_drafts = {
            delivered_paths[path]: {**info, "original_path": path}
            for path, info in outcome.exercise_drafts.items()
            if path in delivered_paths
        }
        run.delivered_paths = delivered_paths
        run.delivered_proposals = delivered_proposals
        run.project_claim_provenance = project_claim_provenance
        return None

    @staticmethod
    def _account_case_medicines(
        run: _RunState, outcome: CandidateOutcome, *, assessment: dict[str, Any], authored: dict[str, Any],
        verdicts: list[dict[str, Any]], statements: list[dict[str, Any]], delivered_paths: dict[str, str],
    ) -> None:
        """Where the plan addresses each current medicine of the record, and how every pair of them was
        assessed (MED-2, R1h, SAF-C): artifact.medication_review and its findings."""
        # A RECORDED CURRENT MEDICINE THE PLAN NEITHER SCHEDULES NOR DECLARES
        # OMITTED IS NAMED TO THE DOCTOR (ledger PL-5 / OM-77). Paracetamol in
        # the ru and uz cases was missing from the schedule with no omission;
        # no gate required either. By identity only, per fact (MED-2): a
        # current, present medication fact is addressed by a DELIVERED schedule
        # row the verifier or the author binds to it, or by an omission that
        # names it in fact_ids (case_medicines.medication_addressing). No drug
        # name is compared and none is added.
        from .case_medicines import medication_addressing, medication_review_for_run

        addressing = medication_addressing(
            assessment=assessment, verdicts=verdicts, statements=statements,
            delivered_paths=delivered_paths,
            omitted_sections=(authored.get("plan") or {}).get("omitted_sections") or [],
        )
        # EVERY PAIR OF THE PATIENT'S CURRENT MEDICINES IS ASSESSED FROM RETRIEVED
        # EVIDENCE OR DISCLOSED AS NOT ASSESSED (SAF-C; hip 092c21f0 delivered one
        # interaction for 13 medicines and nobody could tell which pairs were
        # looked at). The pair ledger is the server's, from identities only.
        outcome.medication_review, pair_findings = medication_review_for_run(
            assessment=assessment, plan=authored.get("plan") or {}, verdicts=verdicts,
            delivered_paths=delivered_paths, addressing=addressing,
            label_requests=getattr(run, "medication_label_requests", None) or {},
            query_audit=outcome.evidence_query_audit, pack=getattr(run, "pack", None) or [],
            safety_searched=getattr(run, "safety_searched", None) or {},
        )
        outcome.findings.extend(pair_findings)
        not_addressed = {row["fact_id"] for row in addressing if row["state"] == "not_addressed"}
        unaddressed = [
            fact for fact in assessment.get("facts") or []
            if isinstance(fact, dict) and str(fact.get("fact_id") or "") in not_addressed
        ]
        if unaddressed:
            outcome.findings.append({
                "kind": "medication_not_addressed",
                "outcome": "DOCTOR_ATTENTION",
                # The doctor adds the medicine to the schedule or records why not.
                "decision_class": "editable_field",
                "detail": (
                    f"{len(unaddressed)} current medicine(s) recorded in the case are neither "
                    "traced to a schedule row nor declared omitted; review the medication schedule."
                ),
                "paths": [str(fact.get("fact_id") or "") for fact in unaddressed],
                "subjects": {
                    str(fact.get("fact_id") or ""): case_fact_subject(fact)
                    for fact in unaddressed if case_fact_subject(fact)
                },
            })

    async def _review_final_plan(self, run: _RunState) -> CandidateOutcome | None:
        """Bind retained claim sources and reconcile the final plan's needs before signing."""
        assessment = run.assessment
        authored = run.authored
        candidates = run.candidates
        run.outcome.presentation_registry_rows = list(candidates)
        content_withheld = run.content_withheld
        coverage_claims = run.coverage_claims
        delivered_paths = run.delivered_paths
        doctor_proposals = run.doctor_proposals
        kept = run.kept
        media_bindings = run.media_bindings
        outcome = run.outcome
        pack = run.pack
        patient_fact_ids = run.patient_fact_ids
        plan_body = run.plan_body
        project_claim_provenance = run.project_claim_provenance
        started = run.started
        target_language = run.target_language
        verdicts = run.verdicts
        # PROCEED OR CAUTION IS THE SERVER'S READING OF THIS RUN (ledger C8-10).
        # The author chose it with no rule and wrote "caution" on 20 of 20 live
        # plans, so the label told the doctor nothing. A drafted plan reads
        # "caution" when anything in it waits on the doctor - an acute or
        # attention review state, withheld or unverified content, an exercise,
        # safety, timeline or proposal awaiting the doctor, or a finding that
        # asks for attention - and "proceed" only when none of that exists.
        # Abstaining verdicts are untouched (they never reach here with a body).
        if str(plan_body.get("verdict") or "proceed").lower() in {"proceed", "caution"}:
            waits = bool(
                str((outcome.safety_review or {}).get("state") or "NORMAL") != "NORMAL"
                or outcome.withheld_paths
                or outcome.exercise_drafts
                or outcome.safety_awaiting_doctor
                or doctor_proposals
                or (outcome.timeline or {}).get("state") == "AWAITING_DOCTOR"
                or any(str(f.get("outcome") or "PROCEED") != "PROCEED" for f in outcome.findings)
            )
            plan_body["verdict"] = "caution" if waits else "proceed"
            plan_body["decision"] = plan_body["verdict"]
        plan_body["claim_provenance"] = project_claim_provenance(
            authored_plan=authored.get("plan") or {},
            delivered_plan=plan_body,
            content_withheld_paths=content_withheld,
            statements=kept,
            verdicts=verdicts,
            evidence_pack=[{"pmid": item.pmid} for item in pack],
            patient_fact_ids=patient_fact_ids,
            clinician_fact_ids=patient_fact_ids,
        )
        # EVERY DOCUMENTED CURRENT PROBLEM REACHES A NEED, A DELIVERED ITEM OR
        # THE DOCTOR (NEED-1). Staging 2026-10-10/11: TKA quadriceps 3/5, hip
        # COPD/sarcopenia/MMSE, ARDS MRC 44/60 and stroke PHQ-9 were accepted
        # facts no need named, and nothing said so. Closed here, on the
        # delivered plan: an exercise serves the need it names, and a
        # delivered item serves the facts its verified provenance cites.
        from .need_closure import close_facts, closure_finding

        exercise_grounding = [
            {"patient_fact_ids": [str((row.get("provenance") or {}).get("patient_fact_id") or "")]}
            for row in kept
            if (match := re.match(r"(phases\.\d+\.exercises\.\d+)", str(row.get("claim_path") or "")))
            and match.group(1) not in content_withheld
            and str((row.get("provenance") or {}).get("channel") or "") == "PATIENT_FACT"
        ]
        outcome.need_closure = close_facts(
            [f for f in assessment.get("facts") or [] if isinstance(f, dict)],
            assessment.get("retrieval_needs") or [],
            plan=authored.get("plan") or {},
            withheld=content_withheld,
            claim_provenance=[*plan_body["claim_provenance"], *exercise_grounding],
        )
        closure_row = closure_finding(outcome.need_closure, assessment.get("facts") or [])
        if closure_row:
            outcome.findings.append(closure_row)
        # PH: what the record documents the patient doing now starts on day 1
        # of the delivered schedule, or the doctor is told the plan defers it.
        from .phase_baseline import current_function_schedule, deferral_findings

        outcome.current_function_schedule = current_function_schedule(
            assessment.get("facts") or [], assessment.get("retrieval_needs") or [], plan_body)
        outcome.findings.extend(deferral_findings(outcome.current_function_schedule, assessment.get("retrieval_needs") or []))
        # CON: each case-wide restriction is carried by a delivered binding alert, or named.
        from .case_restrictions import not_bound_finding, restriction_record

        outcome.case_restrictions = restriction_record(
            assessment.get("_case_restrictions") or [], plan_body, plan_body["claim_provenance"])
        if restriction_row := not_bound_finding(outcome.case_restrictions, assessment.get("facts") or []):
            outcome.findings.append(restriction_row)

        recommendation_coverage = None
        if self._execution.explicit_need_states:
            from .recommendation_coverage import build_coverage
            # Final retained statements supersede the original content after bounded correction.
            final_claims = {str(row.get("claim_path") or ""): row for row in coverage_claims}
            final_claims.update({str(row.get("claim_path") or ""): row for row in kept})
            recommendation_coverage = build_coverage(
                claims=list(final_claims.values()), verdicts=verdicts, candidates=candidates,
                evidence=pack, assessment=assessment, withheld_paths=content_withheld,
                language=target_language, media_bindings=media_bindings, delivered_paths=delivered_paths,
                intake_needs=outcome.evidence_need_routing,
                timeline_review=outcome.timeline,
                drafted_paths=[info.get("original_path", path) for path, info in outcome.exercise_drafts.items()],
            )
            invalid_coverage = [row for row in recommendation_coverage["recommendations"]
                                if row["state"] == "TECHNICAL_FAILURE"
                                # Missing/ambiguous exemption flags cannot turn
                                # a final content refusal into a queued local
                                # KeyError or silently excuse the failed leaf.
                                and not row["withheld"] and row.get("doctor_gated") is not True]
            if invalid_coverage:
                # OBS-STOP: which delivered leaves (path shapes, digits masked) and why, never a value.
                import re as _re
                from collections import Counter as _Counter
                logger.warning(
                    "technical_stop site=recommendation_coverage rows=%d shapes=%s",
                    len(invalid_coverage),
                    dict(_Counter(_re.sub(r"\.\d+", ".N", str(row.get("claim_path") or "")) for row in invalid_coverage)),
                )
                return self._stop(outcome, fp.decide(fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    "Delivered recommendations have unresolved coverage identity or verification."), started)
            # A REQUIRED NEED THE DELIVERED PLAN DOES NOT INDEPENDENTLY COVER
            # IS THE DOCTOR'S DECISION, NOT A DISCARDED PLAN (EV-5). Staging job
            # a0ec0a4d paid three calls for a verified plan (22 supported claims
            # on the need) and was failed over one exercise the verifier had
            # already refused and withheld. Withheld rows never count here
            # (recommendation_coverage); a delivered unresolved row, or a need
            # with no delivered supported claim, is disclosed by name and is an
            # approval prerequisite. The content itself is unchanged: what the
            # verifier refused stays withheld.
            # A conditional exercise question whose need a delivered exercise
            # serves was a contingency the author did not need (EXT); it is not
            # an open requirement.
            from .need_closure import served_need_ids

            served_needs = served_need_ids(authored.get("plan") or {}, content_withheld)
            uncovered = [row for row in recommendation_coverage["intake_requirements"]
                if row.get("required") and row["declared_state"] in {"SUPPORTED", "CLINICAL_EVIDENCE_GAP"}
                and row["doctor_decision_required"]
                and not (row.get("conditional_need_id") and row["conditional_need_id"] in served_needs)]
            if uncovered:
                outcome.findings.append({
                    "kind": UNRESOLVED_INTAKE_COVERAGE, "outcome": "DOCTOR_ATTENTION",
                    "detail": (
                        f"{len(uncovered)} required intake need(s) have no independently supported "
                        "recommendation in the delivered plan. Doctor decision is required before approval."
                    ),
                    "paths": [row["query_id"] for row in uncovered],
                    "subjects": {row["query_id"]: {
                        "text": row["reason"][:SUBJECT_MAX_CHARS], "source": "evidence",
                    } for row in uncovered}})
            # A DELIVERED ITEM IN A GAP STATE THAT NO INTAKE NEED CLAIMS IS STILL
            # A GAP (ledger OM-52). The need loop above reads only rows linked
            # to a need, so 98889e1b delivered an exercise the verifier marked
            # CLINICAL_EVIDENCE_GAP with no finding and no approval gate.
            unlinked = [row for row in recommendation_coverage["recommendations"]
                        if row["state"] in {"CLINICAL_EVIDENCE_GAP", "CONFLICTING_SUPPORT"}
                        and not row["withheld"] and not row["associated_need_ids"]
                        and not row["review_dependency"]]
            if unlinked:
                paths = list(dict.fromkeys(str(row["claim_path"]) for row in unlinked))
                outcome.findings.append({
                    "kind": UNLINKED_EVIDENCE_GAP, "outcome": "DOCTOR_ATTENTION",
                    "detail": (
                        f"{len(paths)} delivered item(s) were judged to lack sufficient evidence and are "
                        "tied to no assessed need. Doctor decision is required before approval."
                    ),
                    "paths": paths,
                    "subjects": subjects_for(paths, plan=authored.get("plan") or {}),
                })
        run.recommendation_coverage = recommendation_coverage
        return None

    async def _sign_artifact(self, run: _RunState) -> CandidateOutcome | None:
        """Assemble and sign the reviewed content, leaving it awaiting the doctor's approval."""
        delivered_proposals = run.delivered_proposals
        kept = run.kept
        kernel_started = run.kernel_started
        media_bindings = run.media_bindings
        outcome = run.outcome
        pack = run.pack
        plan_body = run.plan_body
        recommendation_coverage = run.recommendation_coverage
        started = run.started
        subject = run.subject
        target_language = run.target_language
        verdicts = run.verdicts
        # The run's gaps again, over the final audit: every search the run made
        # (the internal registry refinement included) is in it, and its unread
        # sources are gaps as well.
        from .evidence_gaps import TIMEOUT, evidence_gaps as _evidence_gaps, gap_findings

        final_gaps = _evidence_gaps(
            outcome.evidence_query_audit,
            planned=[*(getattr(run, "planned", None) or []), *(getattr(run, "capped", None) or [])],
            timed_out_ids=[g["query_id"] for g in outcome.evidence_gaps if g["reason"] == TIMEOUT],
        )
        outcome.findings.extend(gap_findings(
            [g for g in final_gaps if g["reason"] != TIMEOUT],
            already=[g["gap_id"] for g in outcome.evidence_gaps],
        ))
        outcome.evidence_gaps = final_gaps
        evidence_gap_review = bool(final_gaps) or any(
            finding.get("kind") in EVIDENCE_GAP_FINDINGS
            or finding.get("kind") in {"drug_label_not_in_evidence_pack", "drug_label_section_unavailable",
                                       "registry_need_decision_invalid"}
            for finding in outcome.findings
        )
        from .safety_domains import label_evidence_coverage

        from app.features.plan_generation.infrastructure.candidate_checkpoint import candidate_contract_hash

        from .registry_assets import delivered_asset_receipts

        outcome.artifact = {
            "registry_refinement": list(outcome.registry_targeting.get('internal_refinement') or []),
            "asset_retrieval": delivered_asset_receipts(outcome.registry_targeting.get("asset_retrieval") or [], plan_body),
            "drug_label_coverage": label_evidence_coverage(outcome.evidence_query_audit, pack),
            # EVERY SAFETY DOMAIN WHOSE EXTERNAL EVIDENCE WAS NOT READ, signed
            # with the plan: domain, source, reason code, affected items,
            # clinician verification required (application/evidence_gaps).
            "evidence_gaps": list(outcome.evidence_gaps),
            **({"recommendation_coverage": recommendation_coverage} if recommendation_coverage is not None else {}),
            "contract_version": CONTRACT_VERSION,
            "candidate_contract_hash": candidate_contract_hash(),
            **({"case_input": outcome.case_input} if outcome.case_input else {}),
            "disposition": outcome.disposition,
            "failure": outcome.failure,
            # B4 — WHOSE PLAN THIS IS.
            #
            # The artifact carried no patient, job or clinic identity, so two
            # runs for two different patients produced a byte-identical
            # signature and one patient's approval delivered another patient's
            # plan. Identity is signed with everything else.
            "subject": dict(subject or {}),
            "policy_version": self._policy.policy_version,
            "policy_hash": self._policy.policy_hash(),
            "target_language": target_language,
            "plan": plan_body,
            "statements": kept,
            "verdicts": verdicts,
            "doctor_review_proposals": delivered_proposals,
            # A disclosed evidence gap needs a recorded Doctor decision on every
            # verification finding before approval, as the clinician-draft
            # policy already requires (domain/findings.reconcile_dispositions,
            # enforced again by the plan writer).
            "requires_verification_findings_review": self._execution.doctor_proposals
            or evidence_gap_review,
            "evidence_pack": [
                {"evidence_id": item.pmid, "pmid": item.pmid, "title": item.title,
                 "retraction_status": item.retraction_status,
                 "publication_types": list(item.publication_types)} for item in pack
            ],
            "evidence_query_audit": list(outcome.evidence_query_audit),
            "evidence_need_routing": list(outcome.evidence_need_routing),
            "safety_domain_audit": list(outcome.safety_domain_audit),
            # The patient's own medicines as this run handled them, shown to
            # the doctor (case_medicines.py; routes.DOCTOR_REVIEW_RECORDS).
            **({"medication_review": dict(outcome.medication_review)} if outcome.medication_review else {}),
            # Source id -> the sex it states (patient_sex, D1); the doctor resolves a disagreement.
            **({"patient_sex_by_source": dict(outcome.patient_sex_by_source)}
               if outcome.patient_sex_by_source else {}),
            "withheld": outcome.withheld_paths,
            "model_authored_exercises": outcome.model_authored_exercises,
            # NOT `phases`. The plan renderer reads `result.phases` as the
            # patient's REHABILITATION phases, so progress phases under that key
            # would draw three orchestration layers where the clinical plan
            # belongs and count zero exercises. The name says which kind it is.
            "progress_phases": outcome.phases(),
            "media_bindings": media_bindings,
            # What the record does not state, disclosed on the plan rather than
            # held on, and the decisions this run took at its gates.
            "disclosed_absences": list(outcome.disclosed_absences),
            "disclosure_provenance": list(outcome.disclosure_provenance),
            "availability_notices": list(outcome.availability_notices),
            "source_preparation_redactions": list(outcome.source_preparation_redactions),
            "gates": list(outcome.gates),
            # The programme timeline: the one claim, the derived structure and
            # its rules, and VERIFIED or AWAITING_DOCTOR. Signed with the rest;
            # the doctor's confirmation is recorded beside it, in
            # `__meta.timeline_confirmation`, by the edit use case.
            "timeline": dict(outcome.timeline),
            # Registry exercises delivered as drafts for the doctor to confirm;
            # the confirmation is recorded in `__meta.exercise_confirmations`.
            "exercise_drafts": dict(outcome.exercise_drafts),
            # Safety leaves the verification did not support: the author's own
            # wording, NOT in the body, marked unverified, for the doctor to
            # adopt, edit or discard. The body stays empty for them and
            # approval stays refused until the doctor writes the section.
            "safety_awaiting_doctor": dict(outcome.safety_awaiting_doctor),
            # The review state and why (safety_review.py). Signed with the plan,
            # so a warning is never silently removed; the doctor's activation
            # decision is recorded beside it in `__meta.acute_review`.
            "safety_review": dict(outcome.safety_review),
            # Documented current problems against needs and the delivered plan (NEED-1).
            "need_closure": dict(outcome.need_closure or {}),
            # PH: the schedule of documented current function (application/phase_baseline).
            "current_function_schedule": list(outcome.current_function_schedule or []),
            # CON: each case-wide restriction and the binding alert that carries it.
            "case_restrictions": list(outcome.case_restrictions or []),
        }
        # NOTHING REACHES A PATIENT WITHOUT A DOCTOR SAYING SO.
        #
        # The artifact leaves this pipeline awaiting review, signed over its own
        # content. Approval binds to the signature, so a plan edited after
        # approval is a different artifact and cannot be delivered as the
        # approved one.
        outcome.segment_seconds["deterministic_kernel"] = round(
            time.monotonic() - kernel_started, 3
        )
        outcome.artifact["approval_state"] = "AWAITING_DOCTOR_REVIEW"
        outcome.artifact["artifact_signature"] = artifact_signature(outcome.artifact)
        outcome.wall_seconds = round(time.monotonic() - started, 3)
        # NOT IN THE ARTIFACT. The artifact is signed above, and an approval
        # binds to that signature; a duration written into it afterwards makes
        # every later recomputation disagree and refuses delivery of a sound
        # plan. Timing is observation about the run, not content of it, so it
        # travels beside the artifact in `safety`, never inside it.
        return outcome

    # ── stages ────────────────────────────────────────────────────────────

    def _assessment_prompt(self) -> str:
        if not self._execution.minimum_evidence:
            return ASSESS_PATIENT_CONTEXT_PROMPT
        before, marker, rest = ASSESS_PATIENT_CONTEXT_PROMPT.partition(
            "Always include a nonempty evidence_queries"
        )
        # The splice replaces the query QUOTA, never the safety-domain
        # paragraph: it is the only path by which a pain limit, stop sign,
        # interaction or precaution can be sourced at all, and the author and
        # verifier refuse an unsourced one (C3-2 / PL-1: cut here, 0 of 64
        # exercises had one; B2B: one question per relevant safety domain).
        _, end, after = rest.partition("SAFETY DOMAINS. In safety_domain_relevance")
        if not marker or not end:
            raise ValueError("Assessment retrieval contract markers are missing")
        return before + (
            "Plan only the minimum external evidence questions necessary for this case. "
            "Use the internal registry first; evidence_queries may be empty when no "
            "external question is necessary. Do not invent a question or patient fact "
            "to satisfy a quota. Mark a query REQUIRED only when it addresses a "
            "specific unresolved need; SUPPLEMENTARY queries are not dispatched under "
            "this policy. Missing patient facts, missing exercise assets and technical "
            "failures are not clinical knowledge gaps and cannot be repaired by literature. "
            "Do not infer that registry membership establishes clinical evidence sufficiency. "
            + ("For every evidence_queries entry, state need_state explicitly. Only "
               "CLINICAL_EVIDENCE_GAP with REQUIRED status authorizes a literature query, "
               "except the one question for each safety domain you mark relevant, which is "
               "always searched. "
               "PATIENT_FACT_MISSING, INTERNAL_ASSET_GAP and CONFLICTING_SUPPORT are "
               "disclosed to the doctor, never repaired by inventing facts or assets. "
               "SUPPORTED is your intake declaration, not independent clinical approval. "
               "State each safety-domain question's need_state truthfully; it is searched "
               "whatever its need_state, because these domains must rest on retrieved evidence. "
               "Write the reason in target_language; PubMed index fields alone use English. "
               if self._execution.explicit_need_states else "") +
            ("Write only condition/intervention/population/phase and search index fields "
             if self._execution.explicit_need_states else "Write query fields ") +
            "in Latin script, with concise English PubMed index terms.\n\n"
        ) + (
            # One sentence for every policy: a required need without a usable
            # source never stops the run (EV-4); it is a disclosed gap.
            "An unanswered REQUIRED evidence need is disclosed to the doctor as an "
            "evidence gap that must be decided before approval; only independently "
            "supported content is delivered. Never mark a need optional merely to "
            "permit authorship.\n\n"
        ) + end + after

    async def _assess(
        self,
        case_text: str,
        source_ids: Sequence[str],
        target_language: str,
        signal: CaseSignal,
        accepted_facts: Sequence[Any] = (),
        *,
        source_redactions: Sequence[Mapping[str, Any]] = (),
        budget_language: str | None = None,
    ) -> tuple[dict[str, Any], StageCall, bool]:
        # THE EXERCISE CATALOGUE IS NOT SENT TO CALL 1 (RG-4). It received all
        # 2,424 canonical names (85.6 KB, ~20k tokens, staging cb795dc4) and
        # copied names with no population attached: other populations'
        # variants in 1/11, 7/14 and 6/14 picks of three live jobs (RG-1).
        # Call 1 names the documented TASKS; the registry resolves each phrase
        # against its own identities and ranks the variants for the case
        # (exercise_repo.pool_for). Only the index vocabulary travels.
        vocabulary = await self._vocabulary()
        budget = self._log_effort_cap("assess_patient_context", budget_for(
            "assess_patient_context",
            signal,
            language=budget_language or target_language,
            remaining_job_seconds=generation_seconds_remaining(self._generation_deadline),
            effort_seconds=self._effort_seconds_by_stage.get("assess_patient_context"),
            effort_headroom=self._effort_headroom,
        ))
        # Verbatim quotations are now required in addition to normalization.
        # Reserve bounded space from the actual UTF-8 input, including Cyrillic,
        # rather than forcing a longer answer into the old summary-only cap.
        quote_allowance = min(8192, math.ceil(len(case_text.encode("utf-8")) / 3))
        budget = dataclasses_replace(
            budget, max_output_tokens=min(32768, budget.max_output_tokens + quote_allowance)
        )
        payload = {
            "case": case_text,
            "source_ids": list(source_ids),
            "target_language": target_language,
            "registry_vocabulary": dict(vocabulary),
        }
        if accepted_facts:
            # THE SEMANTIC WORK SHRINKS WHERE THE RECORD ALREADY DID IT.
            #
            # A patient whose diagnosis, laterality and medications are already
            # structured does not need them extracted again from prose. What
            # does NOT shrink is the rest of layer 1: data quality, acute risk
            # and the evidence questions still run over the whole case, because
            # a well-structured record can state a red flag as plainly as a
            # narrative can — and skipping the acute stage for tidy records is
            # the exact hole this architecture already had to close once.
            payload["already_accepted_facts"] = list(accepted_facts)
        wire_schema = assessment_schema(source_ids, allow_no_external_queries=self._execution.minimum_evidence, explicit_need_states=self._execution.explicit_need_states)
        response = await self._call(
            LLMRequest(
                # THE INVARIANT BLOCKS COME FIRST AND ARE BYTE-IDENTICAL.
                #
                # A provider prefix cache can only reuse a prefix that does not
                # change, so the prompt and the policy go in their own leading
                # blocks and the case goes in the user message. The incumbent
                # measured 0% cache on its two largest stages for the opposite
                # arrangement.
                system=[
                    {"type": "text", "text": self._assessment_prompt()},
                    {"type": "text", "text": self._policy_block()},
                    *_source_preparation_context(source_redactions),
                ],
                user_message=_static_first(payload, ("registry_vocabulary", "target_language")),
                tool_schema=wire_schema,
                # THE ROUTING KEY NAMES WHAT IS THE SAME ACROSS PATIENTS (ledger
                # audit-3 D2-2). The wire schema binds this case's source ids
                # into five enums, so a patient with chart records got a key of
                # their own and identical instructions scattered across cache
                # machines; the unbound schema is the stable part.
                cache_routing_schema=assessment_schema((), allow_no_external_queries=self._execution.minimum_evidence, explicit_need_states=self._execution.explicit_need_states),
                tool_name="assess_patient_context",
                max_output_tokens=budget.max_output_tokens,
                thinking_effort=budget.thinking_effort,
                routing_tier=budget.routing_tier,
                deadline_s=budget.deadline_s,
                generation_stage="assess_patient_context",
                complexity_class=signal.complexity_class,
                technical_attempt_limit=1,
            )
        )
        return (
            response.tool_input,
            self._record("assess_patient_context", 0, response),
            _contract_checked(response, wire_schema),
        )

    async def _author(
        self,
        *,
        assessment: dict[str, Any],
        pack: list[EvidenceArticle],
        candidates: list[RegistryExercise],
        target_language: str,
        signal: CaseSignal,
        original_sources: Mapping[str, str] | None = None,
        by_need: Sequence[Mapping[str, Any]] = (),
        tool_schema: Mapping[str, Any] | None = None,
        presentation_texts: bool = False,
        budget_language: str | None = None,
    ) -> tuple[dict[str, Any], StageCall, bool]:
        # THE VERIFIER'S TIME IS RESERVED BEFORE THE AUTHOR SPENDS IT (ledger
        # LM-17 / E-08). The author was given everything that remained, so a
        # long authoring call left the mandatory verification unfundable and
        # every paid call before it was lost. The author's deadline stops short
        # of the verification reserve (dispatch_budget.STAGE_RESERVE_SECONDS,
        # applied by stage_deadline and again at dispatch); an author call that
        # cannot fund its own minimum beside that reserve is not bought, and
        # the attempt waits for the next one (decision D-1).
        budget = self._log_effort_cap("author_grounded_rehabilitation_plan", budget_for(
            "author_grounded_rehabilitation_plan",
            signal,
            language=budget_language or target_language,
            remaining_job_seconds=generation_seconds_remaining(self._generation_deadline),
            author_model_fixed=self._author_model_fixed,
            effort_seconds=self._effort_seconds_by_stage.get("author_grounded_rehabilitation_plan"),
            effort_headroom=self._effort_headroom,
        ))
        wire_schema = dict(tool_schema or GROUNDED_REHAB_PLAN_SCHEMA)
        presenting: list[dict[str, str]] = []
        if presentation_texts:
            from .llm_functions import AUTHOR_PRESENTATION_TEXTS_PROMPT, with_four_language_texts
            from .plan_presentations import PRESENTATION_TOKEN_EXPANSION

            wire_schema = with_four_language_texts(wire_schema)
            presenting = [{"type": "text", "text": AUTHOR_PRESENTATION_TEXTS_PROMPT}]
            # THE TRANSLATIONS ARE PART OF THIS ONE ANSWER. Its ceiling grows by
            # the measured tokens a presented language needs per English token
            # (ru 2.8, uz 3.7, uz-cyrl 3.9) over the share of the answer that is
            # human-facing prose; the wire cap still bounds it.
            prose_share = 0.35
            expansion = 1.0 + sum(PRESENTATION_TOKEN_EXPANSION.values())
            budget = dataclasses_replace(budget, max_output_tokens=min(
                65536, math.ceil(budget.max_output_tokens * (1 + prose_share * expansion))))
        response = await self._call(
            LLMRequest(
                system=[
                    {"type": "text", "text": AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT},
                    *presenting,
                    {"type": "text", "text": self._policy_block()},
                    *_source_preparation_context(assessment.get("_source_preparation_redactions") or []),
                ],
                user_message=json.dumps(
                    {
                        "target_language": target_language,
                        "accepted_facts": provider_source_facts(assessment),
                        "original_sources": dict(original_sources or {}),
                        "evidence_queries": assessment.get("evidence_queries") or [],
                        "data_quality": assessment.get("data_quality") or {},
                        "required_disclosures": required_disclosures(assessment),
                        "disposition": assessment.get("proposed_disposition"),
                        # Call 1's grounded answer on phasing (owner decision
                        # PL-2), only when it cited this episode's sources.
                        **(
                            {"progression_need": assessment["_progression_need"]}
                            if assessment.get("_progression_need")
                            else {}
                        ),
                        # Only when there is something to say: a NORMAL case sends nothing.
                        **(
                            {"clinical_safety_review": assessment["_clinical_safety_review"]}
                            if (assessment.get("_clinical_safety_review") or {}).get("state")
                            not in (None, "", "NORMAL")
                            else {}
                        ),
                        "evidence": [self._evidence_row(item) for item in pack],
                        # NEED-1: needs the plan answers outside its exercises,
                        # each with the facts it answers; only when there are any.
                        **(
                            {"care_needs": list(assessment["_care_needs"])}
                            if assessment.get("_care_needs")
                            else {}
                        ),
                        # CON: restrictions for all activity, each written once
                        # as a binding safety alert; only when there are any.
                        **(
                            {"case_restrictions": list(assessment["_case_restrictions"])}
                            if assessment.get("_case_restrictions")
                            else {}
                        ),
                        # Only when there is something to say: the external
                        # evidence this case asked for and could not be read
                        # (EVIDENCE GAPS in the prompt; application/evidence_gaps).
                        **(
                            {"evidence_gaps": list(assessment["_evidence_gaps"])}
                            if assessment.get("_evidence_gaps")
                            else {}
                        ),
                        # REGISTRY FIRST (SPEC-ORCHESTRATOR). With Call 1's
                        # needs, each need's own candidates from the whole
                        # registry, ranked, with the stored instruction in the
                        # plan language; no media availability or scores. A legacy
                        # assessment keeps the flat pool. An exercise outside
                        # the registry must cite retrieved evidence or is
                        # withheld by the server.
                        **(
                            self._author_registry_context(
                                by_need, candidates, target_language,
                                reviewed_locales=presentation_texts,
                            )
                            if by_need
                            else {
                                "registry_candidates": [
                                    self._candidate_row(
                                        item, target_language, reviewed_locales=presentation_texts
                                    )
                                    for item in candidates
                                ]
                            }
                        ),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                tool_schema=wire_schema,
                tool_name="author_grounded_rehabilitation_plan",
                max_output_tokens=budget.max_output_tokens,
                thinking_effort=budget.thinking_effort,
                routing_tier=budget.routing_tier,
                deadline_s=budget.deadline_s,
                generation_stage="author_grounded_rehabilitation_plan",
                complexity_class=signal.complexity_class,
            )
        )
        # Retired and server-owned keys are dropped here as well as in the
        # recovery wrapper, so the pipeline grades the current contract with
        # any provider in front of it (HX B-09 / L-17).
        return (
            current_author_answer(response.tool_input),
            self._record("author_grounded_rehabilitation_plan", 0, response),
            _contract_checked(response, wire_schema),
        )

    # ── unmet registry needs: withheld and disclosed (no continuation) ─────

    @staticmethod
    def _need_subjects(
        by_need: Sequence[Mapping[str, Any]], need_ids: Sequence[str]
    ) -> dict[str, dict[str, str]]:
        """Each need named by its own words: Call 1's English search phrase for it."""
        queries = {str(n.get("need_id")): str(n.get("query") or "") for n in by_need}
        return {
            f"need_decisions.{need_id}": {"text": queries[need_id][:SUBJECT_MAX_CHARS], "source": "registry"}
            for need_id in need_ids
            if queries.get(need_id)
        }

    async def _resolve_media_gaps(
        self, outcome: "CandidateOutcome", plan_body: Mapping[str, Any], media_bindings: list[dict[str, Any]],
        registry_rows: Mapping[str, RegistryExercise], gap_queries: Mapping[str, str], known_identifiers: Any,
    ) -> None:
        """THE ONE MEDIA-RESOLUTION STAGE (root V2), after admission settled every binding.

        Every occurrence whose video is not deliverable - a refused reviewed video
        (NATIVE_MEDIA_*), an unreviewed one, an exercise with no library row - is a
        video gap: the shared internal associations are searched (no automated
        external search, V3), the receipt is recorded at the final path, and the
        binding names its gap. Its lifecycle is `none` ("No internal video available
        -> + Add Video"); a missing video never blocks the plan (owner rule 2).
        """
        from app.features.plan_generation.application.registry_assets import discover_missing_assets

        receipts = await discover_missing_assets(
            self._exercises, plan_body, registry_rows, languages=(), deadline=self._generation_deadline,
            gap_queries=gap_queries, known_identifiers=known_identifiers,
            media_bindings=media_bindings, kinds=("video",),
        )
        if not receipts:
            return
        outcome.registry_targeting.setdefault("asset_retrieval", []).extend(receipts)
        by_path = {path: receipt for receipt in receipts for path in receipt["paths"]}
        for binding in media_bindings:
            receipt = by_path.get(str(binding.get("claim_path") or ""))
            if receipt is not None:
                binding["media_gap"] = {
                    "request_id": receipt["request_id"], "state": receipt["state"],
                    "internal_state": receipt.get("internal_state"), "external_state": receipt.get("external_state"),
                    "internal_candidates": len(receipt.get("assets") or []),
                }

    def _disclose_undelivered_decisions(
        self, outcome: "CandidateOutcome", plan: Mapping[str, Any], by_need: Any, content_withheld: set[str]
    ) -> None:
        """FIT-3: a need decided REGISTRY(X) is delivered with X or named unmet (staging bdd24020 transfers)."""
        decisions = {
            str(row["need_id"]): row for row in outcome.registry_targeting.get("need_decisions") or []
            if isinstance(row, Mapping)
        }
        disclosed = {str(g.get("need_id")) for g in outcome.registry_targeting.get("gaps_withheld") or []}
        rows = undelivered_registry_decisions(plan, content_withheld, decisions, disclosed)
        if not rows:
            return
        outcome.registry_targeting.setdefault("gaps_withheld", []).extend(
            {"need_id": r["need_id"], "reason": REGISTRY_DECISION_NOT_DELIVERED, "registry_ids": [r["registry_id"]]}
            for r in rows
        )
        outcome.findings.extend(undelivered_registry_decision_findings(rows, by_need or []))

    def _withhold_gaps(
        self,
        outcome: "CandidateOutcome",
        rows: Sequence[Mapping[str, Any]],
        by_need: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        """Every gap that ends without a cited exercise, named to the doctor."""
        if not rows:
            return
        outcome.registry_targeting.setdefault("gaps_withheld", []).extend(
            {"need_id": str(row["need_id"]), "reason": str(row["reason"])} for row in rows
        )
        # One finding per reason, so each need's row states its own receipt (EXT).
        by_reason: dict[str, list[str]] = {}
        for row in rows:
            by_reason.setdefault(str(row["reason"]), []).append(str(row["need_id"]))
        for reason, ids in by_reason.items():
            outcome.findings.append({
                "kind": REGISTRY_GAP_EXERCISE_WITHHELD,
                "outcome": "DOCTOR_ATTENTION",
                "reason": reason,
                "detail": (
                    f"{len(ids)} exercise need(s) remain unresolved; no exercise was added for them. "
                    "Search availability, clinical rejection and deferred retrieval are distinct reasons: "
                    + ", ".join(f"{need_id}:{reason}" for need_id in ids[:6])
                ),
                "paths": [f"need_decisions.{need_id}" for need_id in ids],
                "subjects": self._need_subjects(by_need, ids),
            })

    async def _fill_registry_gaps(
        self,
        *,
        outcome: "CandidateOutcome",
        gaps: list[dict[str, Any]],
        by_need: Sequence[Mapping[str, Any]],
        authored: dict[str, Any],
        statements: list[dict[str, Any]],
        pack: list[EvidenceArticle],
        assessment: dict[str, Any],
        target_language: str,
        signal: CaseSignal,
        refined: Sequence[Mapping[str, Any]] = (),
        candidates: Sequence[RegistryExercise] = (),
        need_decisions: dict[str, dict[str, Any]] | None = None,
        receipts: Mapping[str, str] | None = None,
    ) -> list[EvidenceArticle]:
        """Account for external exercises authored from the existing pack.

        This is citation admission, not proof of suitability: normal body
        validation and the independent Verify stage still judge each claim.
        No extra dispatch, clinical inference or evidence fabrication occurs.
        """
        pmids = {str(article.pmid) for article in pack}
        grounded_needs = set()
        for phase in (authored.get("plan") or {}).get("phases") or []:
            for exercise in phase.get("exercises") or []:
                cited = {str(p) for p in exercise.get("evidence_pmids") or []}
                if not exercise.get("exercise_id") and cited and cited <= pmids:
                    grounded_needs.add(str(exercise.get("need_id") or ""))
        unmet = [g for g in gaps if str(g["need_id"]) not in grounded_needs]
        # FIT-2: rows the internal re-search found reach the doctor; the need is
        # never reported as having no library fit (staging 100cedf4, 092c21f0).
        found = {
            need_id: rows
            for need_id, rows in library_rows_found_for_gaps(
                refined, outcome.registry_targeting.get("internal_refinement")
            ).items()
            if need_id in {str(g["need_id"]) for g in unmet}
        }
        if found:
            outcome.registry_targeting.setdefault("gaps_withheld", []).extend(
                {"need_id": need_id, "reason": REASON_GAP_ROWS_FOUND, "registry_ids": list(rows)}
                for need_id, rows in found.items()
            )
            outcome.findings.extend(
                library_rows_found_findings(found, self._need_subjects(by_need, list(found)))
            )
        self._withhold_gaps(outcome, [
            {"need_id": g["need_id"], "reason": (receipts or {}).get(str(g["need_id"]), GAP_REASON_NOT_PLANNED)}
            for g in unmet if str(g["need_id"]) not in found
        ], by_need)
        return pack

    def _apply_patches(
        self,
        statements: list[dict[str, Any]],
        patches: list[dict[str, Any]],
        pack: list[EvidenceArticle],
        *,
        rejected: Iterable[str] = (),
        candidates: Iterable[RegistryExercise] = (),
        patient_fact_ids: set[str] | None = None,
        plan: dict[str, Any] | None = None,
        narrowed: dict[str, str] | None = None,
        target_language: str = "",
    ) -> tuple[list[dict[str, Any]], list[str], list[str]]:
        """A patch may replace, withhold or abstain — and cite nothing new.

        BOUNDED TO WHAT WAS REJECTED. The repair is handed the rejected paths
        and may touch only those; a patch to an accepted claim is ignored
        (Codex finding 8). Every channel's citation is rechecked for
        membership. Structured leaves require decoded, whole-plan-validated
        JSON values; prose can never silently replace a clinical dose.
        """
        pmids = {item.pmid for item in pack}
        registry_rows = {item.exercise_id: item for item in candidates}
        registry_ids = set(registry_rows)
        allowed_paths = set(str(p) for p in rejected)
        by_path = {str(s.get("claim_path")): s for s in statements}
        repaired: list[str] = []
        dropped: list[str] = []
        patch_counts: dict[str, int] = {}
        for patch in patches:
            counted = canonical_claim_path(patch.get("claim_path")) or str(
                patch.get("claim_path") or ""
            )
            patch_counts[counted] = patch_counts.get(counted, 0) + 1
        for patch in patches:
            path = canonical_claim_path(patch.get("claim_path")) or str(
                patch.get("claim_path") or ""
            )
            if path not in by_path or (allowed_paths and path not in allowed_paths):
                continue
            action = str(patch.get("action") or "")
            if action != "REPLACE" or patch_counts[path] != 1:
                dropped.append(path)
                by_path.pop(path, None)
                continue
            updated_plan = None
            if not path.startswith("statements."):
                updated_plan = replacement_plan(
                    plan or {},
                    path,
                    patch.get("plan_value_json"),
                    allowed_paths=allowed_paths & set(consequential_plan_leaves(plan or {})),
                    schema=DELIVERED_PLAN_SCHEMA,
                )
                if updated_plan is None or body_source_violations(
                    updated_plan,
                    evidence_ids=pmids,
                    registry_ids=registry_ids,
                    fact_ids=patient_fact_ids or set(),
                ):
                    dropped.append(path)
                    by_path.pop(path, None)
                    continue
                unbound = repaired_exercise_unbound(
                    plan_leaf(plan or {}, path),
                    plan_leaf(updated_plan, path),
                    registry_rows,
                    target_language,
                )
                if unbound:
                    # THE REPAIR MAY KEEP OR REPLACE A REGISTRY EXERCISE, NEVER
                    # UNBIND ONE. Staging f3b3bcee lost a whole plan at
                    # `bind_demonstrations` (registry_binding_missing) after a
                    # repair; a replacement without the registry id silently
                    # turned a registry exercise into a model-authored one, and
                    # one naming a row with no stored name in the plan language
                    # stopped the job. The replacement is refused exactly like
                    # any unrepaired rejection: the original registry exercise
                    # becomes the doctor's draft, or is withheld and disclosed.
                    if narrowed is not None:
                        narrowed[path] = unbound
                    dropped.append(path)
                    by_path.pop(path, None)
                    continue
            provenance = (
                by_path[path].get("provenance")
                if by_path[path].get("disclosure_source")
                else patch.get("provenance") or by_path[path].get("provenance") or {}
            )
            channel = str(provenance.get("channel") or "")
            if channel == "GENERAL_EVIDENCE":
                cited_all = [
                    str(provenance.get(key) or "")
                    for key in ("pmid", "evidence_id")
                    if provenance.get(key)
                ]
                admitted = bool(cited_all) and all(value in pmids for value in cited_all)
            elif channel == "REGISTRY":
                admitted = str(provenance.get("registry_id") or "") in registry_ids
            elif channel in {"PATIENT_FACT", "CLINICIAN_FACT"}:
                key = "patient_fact_id" if channel == "PATIENT_FACT" else "clinician_fact_id"
                cited = str(provenance.get(key) or "")
                admitted = bool(cited) and (patient_fact_ids is None or cited in patient_fact_ids)
            elif channel == "DERIVED_STRUCTURE":
                admitted = True
            else:
                admitted = False
            if not admitted:
                dropped.append(path)
                by_path.pop(path, None)
                continue
            if is_safety_leaf(path):
                substitution = safety_replacement_narrows(
                    by_path[path].get("provenance"),
                    provenance,
                    plan_leaf(plan or {}, path),
                    plan_leaf(updated_plan, path) if updated_plan is not None else patch.get("text"),
                )
                if substitution:
                    if narrowed is not None:
                        narrowed[path] = substitution
                    dropped.append(path)
                    by_path.pop(path, None)
                    continue
            replacement = dict(by_path[path])
            if updated_plan is not None:
                plan.clear()
                plan.update(updated_plan)
                replacement["text"] = "Plan leaf after bounded repair: " + patch["plan_value_json"]
            else:
                replacement["text"] = str(patch.get("text") or replacement.get("text") or "")
            replacement["provenance"] = provenance
            by_path[path] = replacement
            repaired.append(path)
        ordered = [
            by_path[str(s.get("claim_path"))]
            for s in statements
            if str(s.get("claim_path")) in by_path
        ]
        return ordered, repaired, dropped


def build_candidate_pipeline(
    *,
    llm: Any,
    evidence_retriever: Any,
    exercise_repo: Any,
    policy: VersionedPolicyBundle,
    provider_name: str = "openai",
    settings: Any = None,
    **kwargs: Any,
) -> CandidatePipeline:
    """Construct the pipeline with the configured evidence bounds."""
    if settings is None:
        from app.features.plan_generation.settings import get_plan_v2_settings

        settings = get_plan_v2_settings()
    if "author_model_fixed" not in kwargs:
        # The OpenAI provider authors with OPENAI_REHAB_AUTHOR_MODEL whatever the
        # routing tier (openai_provider.py); the budget must know (LM-4). The
        # Claude adapter always pins AUTHOR to claude-opus-5-5 (anthropic_provider).
        from app.core.config import settings as app_settings

        kwargs["author_model_fixed"] = provider_name == "anthropic" or (
            provider_name == "openai"
            and bool(str(getattr(app_settings, "OPENAI_REHAB_AUTHOR_MODEL", "") or "").strip())
        )
    if "effort_seconds_by_stage" not in kwargs and provider_name == "anthropic":
        from app.features.plan_generation.infrastructure.anthropic_provider import effort_seconds_by_stage

        kwargs["effort_seconds_by_stage"] = effort_seconds_by_stage()
        kwargs["effort_headroom"] = float(getattr(settings, "PLAN_V2_EFFORT_DEADLINE_HEADROOM", 1.25))
    return CandidatePipeline(
        llm=llm,
        evidence_retriever=evidence_retriever,
        exercise_repo=exercise_repo,
        policy=policy,
        provider_name=provider_name,
        evidence_deadline_s=float(getattr(settings, "PLAN_V3_EVIDENCE_DEADLINE_SECONDS", 60)),
        max_evidence_queries=int(getattr(settings, "PLAN_V3_MAX_EVIDENCE_QUERIES", 8)),
        retrieval_top_k=int(getattr(settings, "PLAN_GENERATION_RETRIEVAL_TOP_K", 5)),
        **kwargs,
    )
