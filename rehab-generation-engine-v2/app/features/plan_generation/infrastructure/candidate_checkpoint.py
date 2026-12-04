"""Encrypted, tenant/lease-bound checkpoints for the three-layer candidate.

Each write commits before the next external operation. Existing encrypted call
ledger bodies are referenced instead of duplicated. Evidence and registry
snapshots keep resumed author/verifier prompts stable, including empty results.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from dataclasses import asdict, fields
from typing import Any

from app.core.db_retry import retry_db_outage
from app.core.db_thread import db_in_thread
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryError
from app.features.plan_generation.application.dispatch_budget import read_within_lease
from app.features.plan_generation.application.generation_strategy import SINGLE_REQUEST_STAGE
from app.features.plan_generation.application.generation_condition import (
    LOGICAL_CALL_1,
    LOGICAL_CALL_2,
    LOGICAL_CALL_3,
    STAGE_OWNER,
)
from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    LLMResponse,
    RegistryExercise,
    RegistryVocabulary,
    RegistryPool,
)
from app.features.plan_generation.infrastructure.call_recorder import ClaimNotCurrentError
from app.features.plan_generation.infrastructure.evidence_retriever import capture_call_audit
from app.features.plan_generation.infrastructure.unresolved_dispatch import (
    DISPATCH_CLAIM_KEY,
    DISPATCH_FLOOR_KEY,
    EPISODE_FLOOR_KEY,
    NEVER_SENT_ERROR,
    TERMINAL_STATUSES,
    UNCERTAIN_STATES,
    dispatch_rows,
)


class CheckpointContractChanged(CandidateRecoveryError):
    """The job was checkpointed under prompts, schemas or a policy this build no
    longer runs. Replaying it would put an old layer's output under a new
    contract, and re-buying it unasked would hide the change. The job fails as
    CONTRACT_CHANGED, retryable; the doctor's retry discards the checkpoint and
    runs every layer under the new contract (program C5)."""

    code = "CONTRACT_CHANGED"


def snapshot_key(kind: str, payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return kind + ":" + hashlib.sha256(raw.encode()).hexdigest()


logger = logging.getLogger(__name__)

_RETIRED_CONTRACT_HASH_INPUTS = Path(__file__).with_name("retired_contract_hash_inputs.json")


def _retired_contract_hash_inputs() -> dict[str, Any]:
    """The last hashed values of contract parts nothing sends any more (data, not code)."""
    return json.loads(_RETIRED_CONTRACT_HASH_INPUTS.read_text(encoding="utf-8"))


def candidate_contract_hash() -> str:
    from app.features.plan_generation.application import llm_functions as contracts
    from app.features.plan_generation.application import candidate_pipeline as pipeline
    from app.features.plan_generation.policy.execution_contract import ExecutionContract

    # A deployment changing any prompt/schema may not silently replay a prior
    # clinical assessment or start a second paid assessment in its old job.
    payload = {
        name: getattr(contracts, name)
        for name in (
            "CONTRACT_VERSION",
            "ASSESS_PATIENT_CONTEXT_PROMPT",
            "PATIENT_CONTEXT_ASSESSMENT_SCHEMA",
            "AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT",
            "GROUNDED_REHAB_PLAN_SCHEMA",
            "VERIFY_COMPLETE_ARTIFACT_PROMPT",
            "ARTIFACT_VERIFICATION_SCHEMA",
            "REPAIR_REJECTED_ARTIFACT_PATHS_PROMPT",
            "ARTIFACT_REPAIR_SCHEMA",
        )
    }
    # The emitted assessment contract is policy-dependent. Hashing only its
    # base constants let a minimum-evidence prompt or source-binding change
    # replay an assessment made under a different provider contract. Bind both
    # execution variants through the same builders used by the actual caller.
    # Request-specific IDs are already bound by the encrypted call ledger.
    effective = []
    for minimum_evidence in (False, True):
        probe = object.__new__(pipeline.CandidatePipeline)
        probe._execution = ExecutionContract(minimum_evidence=minimum_evidence)
        effective.append({
            "prompt": probe._assessment_prompt(),
            "schema": pipeline.assessment_schema(
                ("case_history",), allow_no_external_queries=minimum_evidence
            ),
        })
    payload["effective_assessment_contracts"] = effective
    # THE BUDGET THAT PRODUCES AN ANSWER IS PART OF ITS IDENTITY (staging 2026-10-17 15:11,
    # jobs c7c1decf/522998e0: a run under a changed effort policy adopted the 11:35 jobs'
    # effort-low assessments because prompt, schema and policy hashes were identical; Fable,
    # FABLE-C28-AUDIT item 2). The stage base budgets, the measured effort-seconds tables,
    # the headroom and the stage reserves are hashed with the contract: a deployment that
    # changes what a stage is allowed to spend never replays an answer bought under less.
    from app.features.plan_generation.application import candidate_budget
    from app.features.plan_generation.application import dispatch_budget
    from app.features.plan_generation.infrastructure.anthropic_provider import effort_seconds_by_stage

    payload["stage_budget_policy"] = {
        "base": {stage: {"routing_tier": b.routing_tier, "thinking_effort": b.thinking_effort, "max_output_tokens": b.max_output_tokens}
                 for stage, b in sorted(candidate_budget._BASE.items())},
        "effort_seconds": effort_seconds_by_stage(),
        "stage_reserve_seconds": dict(sorted(dispatch_budget.STAGE_RESERVE_SECONDS.items())),
    }
    from . import verdict_wire
    payload["verdict_wire_contract"] = {
        "version": verdict_wire.VERDICT_WIRE_VERSION,
        "fields": verdict_wire.FIELD_NAMES,
        "instruction": verdict_wire.WIRE_INSTRUCTION,
    }
    from app.features.plan_generation.application import plan_presentations

    # Derived clinical prose is part of the executable contract too. A revised
    # translator or fidelity verifier must invalidate reuse and checkpoints,
    # even when the base clinical engine's manual version is unchanged.
    # The four presentations come from the author's and verifier's own answers
    # (three calls); a doctor's edit is propagated in at most two requests.
    from app.features.plan_generation.application import llm_functions as presentation_contracts
    from app.features.plan_generation.application import presentation_propagation
    from app.features.plan_generation.application import numeric_equivalence

    payload["presentation_contract"] = {
        "master_version": plan_presentations.MASTER_CONTRACT,
        "presentation_version": plan_presentations.PRESENTATION_CONTRACT,
        "scheduling_version": plan_presentations.PRESENTATION_SCHEDULING_CONTRACT,
        "numeric_equivalence_version": numeric_equivalence.CONTRACT,
        "numeric_verify_prompt": numeric_equivalence.VERIFY_PROMPT,
        "numeric_edit_context_prompt": numeric_equivalence.EDIT_CONTEXT_PROMPT,
        "author_prompt": presentation_contracts.AUTHOR_PRESENTATION_TEXTS_PROMPT,
        "verify_prompt": presentation_contracts.VERIFY_PRESENTATION_TEXTS_PROMPT,
        "author_schema": presentation_contracts.with_four_language_texts(contracts.GROUNDED_REHAB_PLAN_SCHEMA),
        "verify_schema": presentation_contracts.with_presentation_fidelity(
            contracts.ARTIFACT_VERIFICATION_SCHEMA, ("p0",)),
        "numeric_verify_schema": presentation_contracts.with_presentation_fidelity(
            contracts.ARTIFACT_VERIFICATION_SCHEMA, ("p0",), include_numeric=True),
        "propagation_prompt": presentation_propagation.PROPAGATION_PROMPT,
        "propagation_verify_prompt": presentation_propagation.PROPAGATION_VERIFY_PROMPT,
    }
    from app.features.plan_generation.infrastructure.registry_retrieval import RETRIEVAL_CONTRACT_VERSION
    payload["registry_retrieval_contract"] = RETRIEVAL_CONTRACT_VERSION
    from app.features.plan_generation.application.pipeline.registry_refinement import REFINEMENT_CONTRACT
    payload['registry_refinement_contract'] = REFINEMENT_CONTRACT
    # THE RETIRED GAP CONTINUATION, FROZEN AS HASH INPUT ONLY. Its prompt and
    # its two effective schemas were hashed while the code that could send them
    # existed; under the three-call contract nothing sends them, and the code is
    # gone. Their exact last values stay in the payload as data, so removing
    # dead code is not a contract change: a checkpoint written by the build
    # before the removal keeps its hash and still loads (CONTRACT_CHANGED is for
    # a change to what a call SENDS). Never edited: a frozen value cannot drift.
    payload.update(_retired_contract_hash_inputs())
    from app.features.plan_generation.application.registry_assets import ASSET_DISCOVERY_CONTRACT_VERSION
    payload["asset_discovery_contract"] = ASSET_DISCOVERY_CONTRACT_VERSION
    return snapshot_key("contract", payload).partition(":")[2]


# The parts of a run that write checkpoint entries, in run order. Evidence
# snapshots sit between layers 1 and 2; the registry pool is chosen by layer
# 1's registry_targeting, so its snapshots go with layer 1.
EVIDENCE = "evidence"
RESET_ORDER = (LOGICAL_CALL_1, EVIDENCE, LOGICAL_CALL_2, LOGICAL_CALL_3)
# The part that produced the content a failure was judged on, by the job's
# progress_step at failure (mark_failed keeps it). Content judged in
# verification or repair is authored content: verifying the same plan again
# reaches the same judgement, so the retry re-authors.
_PRODUCER = {
    "assess_patient_context": LOGICAL_CALL_1,
    "check_readiness": LOGICAL_CALL_1,
    "retrieve_evidence": EVIDENCE,
    "author_grounded_rehabilitation_plan": LOGICAL_CALL_2,
    SINGLE_REQUEST_STAGE: STAGE_OWNER[SINGLE_REQUEST_STAGE],
    # This backend substage judges the completed author's body before calling
    # the verifier. A retry must not replay the same refused author response.
    "validate_prescriptions": LOGICAL_CALL_2,
    "verify_complete_artifact": LOGICAL_CALL_2,
    "repair_rejected_artifact_paths": LOGICAL_CALL_2,
    "recheck_repaired_artifact_paths": LOGICAL_CALL_2,
    # C6-3: the post-verification checks (disclosure contract, coverage
    # identity, registry binding) judge authored and verified content at this
    # step. It was unmapped, so a retryable content code decided here (e.g.
    # missing_required_fields) reset NOTHING and the retry replayed every
    # completed answer straight into the same stop.
    "bind_demonstrations": LOGICAL_CALL_2,
}
# Steps at which no model output is judged: reading the case, the catalogue,
# and saving the finished review. A failure there is the server's or the
# source's, and the retry re-runs the read with every completed answer kept.
# Every progress step is in exactly one of the two maps
# (test_every_progress_step_has_a_stated_retry_reset).
NON_CONTENT_STEPS = frozenset(
    {
        "queued",
        "waiting_for_capacity",
        # A wait for the AI service judged no content (jobs/ai_service_wait).
        "waiting_for_ai_service",
        "prepare_case",
        "match_exercises",
        "prepare_review",
        "awaiting_restart",
        "resuming_after_restart",
        # The verified English draft is retained; presentation availability
        # does not invalidate or repurchase completed clinical stages.
        "presentations_incomplete",
        "done",
    }
)
# ...except a verdict at those steps on the VERIFIER's own output, which
# re-verifies only. By the job's code: a batch's envelope check fails with the
# bare family (its LayerCallFailed has no classified cause), the merged-verdict
# check with invalid_json or unknown_id_referenced. missing_required_fields is
# also the delivered body's verdict there, so it keeps authoring, which
# re-verifies too.
_VERIFIER_OUTPUT = {
    "CANDIDATE_TECHNICAL_FAILURE": LOGICAL_CALL_3,
    "CANDIDATE_TECHNICAL_FAILURE:INVALID_JSON": LOGICAL_CALL_3,
    "CANDIDATE_TECHNICAL_FAILURE:UNKNOWN_ID_REFERENCED": LOGICAL_CALL_3,
}
# Codes the job runtime writes itself: a watchdog, the reaper, restart
# recovery, a failed audit write after a finished plan, a database that stayed
# unreachable. They judge no content, so with no unfinished record the retry
# resets nothing, as a crash resume.
_RUNTIME_CODES = frozenset(
    {
        "JOB_TIMEOUT",
        # Transport/deadline failure judged no evidence content. Completed
        # searches remain valid; missing snapshots are retrieved on resume.
        "EVIDENCE_SOURCE_UNREACHABLE",
        # C4-7: refused before any dispatch for want of deadline; it judged
        # nothing, so nothing is reset (a reset would re-buy finished calls).
        "GENERATION_DEADLINE_REACHED",
        "STALE_ABANDONED",
        "PROCESS_RESTART",
        "EVIDENCE_LEDGER_WRITE_FAILED",
        "DATABASE_UNAVAILABLE",
        "CANDIDATE_DISPATCH_UNRESOLVED",
    }
)


# On a pending record (keys defined beside their reader, unresolved_dispatch):
# EPISODE_FLOOR_KEY, the call floor of the episode that dispatched it, which
# reconciliation by prompt searches above and nowhere lower; DISPATCH_FLOOR_KEY,
# the job's highest call id when `pending` was written, above which its own
# reservation must lie; DISPATCH_CLAIM_KEY, the claim that wrote it.


def completed_receipt(db: Any, job_id: str, record: dict[str, Any], *, current_floor: Any):
    """The completed, schema-valid receipt of one checkpointed dispatch, or None.

    `current_floor()` is the job's latest episode floor, read only for a record
    written before records carried their own.
    """
    from app.models.plan_generation_call import PlanGenerationCall
    from app.features.plan_generation.application.llm_functions import answer_schema_violations

    query = db.query(PlanGenerationCall).filter(
        PlanGenerationCall.job_id == job_id,
        PlanGenerationCall.refresh_id.is_(None),
        PlanGenerationCall.prompt_sha == record["prompt_sha"],
        PlanGenerationCall.stage == record["stage"],
        PlanGenerationCall.outcome == "completed",
    )
    if record.get("call_id") is not None:
        query = query.filter(PlanGenerationCall.id == record["call_id"])
    else:
        # Found by prompt alone, the answer must come from the episode that
        # made the dispatch: after a retry reset this key, the previous
        # episode's answer for the same prompt is the one that failed.
        floor = record.get(EPISODE_FLOOR_KEY)
        query = query.filter(PlanGenerationCall.id > (current_floor() if floor is None else floor))
    row = query.order_by(PlanGenerationCall.id.desc()).first()
    if row is None or not isinstance(row.response_json, dict):
        return None
    if answer_schema_violations(record["stage"], row.response_json, record["schema"]):
        return None
    return row


def dispatch_reserved(db: Any, job_id: str, record: dict[str, Any]) -> bool:
    """Whether a physical call was reserved for this checkpointed dispatch.

    False proves it never left the process (call_recorder: "No row, no
    dispatch") once nothing can reserve for it any more: a terminal job, or a
    later claim, since the reservation is fenced on the claim that made it.
    """
    from app.models.plan_generation_call import PlanGenerationCall

    if not isinstance(record.get("stage"), str) or not record.get("prompt_sha"):
        return True  # a dispatch that cannot be named cannot be proven unsent
    rows = (
        db.query(PlanGenerationCall.id, PlanGenerationCall.stage, PlanGenerationCall.prompt_sha)
        .filter(
            PlanGenerationCall.job_id == job_id,
            PlanGenerationCall.refresh_id.is_(None),
            PlanGenerationCall.stage == record.get("stage"),
            PlanGenerationCall.prompt_sha == record.get("prompt_sha"),
        )
        .all()
    )
    return bool(dispatch_rows(rows, record))


def _part(key: str) -> str | None:
    """The part of the run an entry belongs to: llm:<stage>:<sha>, retry:<stage>,
    evidence:<sha>, registry:<...>."""
    kind, _, rest = key.partition(":")
    if kind in ("llm", "retry"):
        stage = rest.partition(":")[0]
        return STAGE_OWNER.get(stage, stage)
    return {"evidence": EVIDENCE, "registry": LOGICAL_CALL_1}.get(kind)


def _rank(part: str | None) -> int:
    return RESET_ORDER.index(part) if part in RESET_ORDER else len(RESET_ORDER)


def reset_for_retry(
    document: dict[str, Any], *, error_code: str | None = None, progress_step: str | None = None
) -> tuple[dict[str, Any], list[dict[str, Any]], str | None]:
    """The checkpoint a doctor's retry resumes from, what it reset, and where
    the reset starts (C5). A retry must dispatch fresh whatever decided the
    failure; replaying it reproduces the failure.

    Unknown pending/interrupted dispatches retain their exact identity until
    durable receipts reconcile them. Neither a retry nor a new worker may
    erase the evidence that paid work may already exist.

    (a) Known unfinished records reset: failed or deferred.
        Their layers' `retry:<stage>` claims go with them, so the fresh
        dispatch is attempt 0 with its one technical retry (C2). Completed
        siblings replay. Unknown dispatches return unchanged before this step.
    (b) Only when (a) finds nothing, the failure was decided on completed
        content: everything from the part that produced it on resets
        (_PRODUCER, _VERIFIER_OUTPUT). The author's evidence_unavailable
        abstention resets from the evidence snapshots. A _RUNTIME_CODES
        failure judged nothing and resets nothing.
    (c) Every registry snapshot is dropped: the retry reads the catalogue as it
        is now (OM-6).
    CONTRACT_CHANGED discards the whole checkpoint; the caller does that.

    The reset record for the manual_retry event holds each reset call's key
    (stage and prompt hash), attempts and error type. No clinical text.
    """
    entries = dict(document.get("entries") or {})
    if any(
        key.startswith("llm:") and isinstance(value, dict)
        and value.get("state") in {"pending", "interrupted"}
        for key, value in entries.items()
    ):
        return {**document, "entries": entries}, [], None
    unfinished = [
        key
        for key, value in entries.items()
        if key.startswith("llm:") and isinstance(value, dict) and value.get("state") != "complete"
    ]
    # Normalised as class_for_code normalises: stripped, any case.
    code = (error_code or "").strip().upper()
    step = (progress_step or "").strip()
    if unfinished:
        parts = {_part(key) for key in unfinished}
        reset = unfinished + [
            key for key in entries if key.startswith("retry:") and _part(key) in parts
        ]
        start = min(parts, key=_rank)
    elif code.partition(":")[0] in _RUNTIME_CODES:
        reset, start = [], None
    else:
        if "EVIDENCE_UNAVAILABLE" in code.split(":")[1:]:
            start = EVIDENCE
        elif step in (
            "verify_complete_artifact",
            "repair_rejected_artifact_paths",
            "recheck_repaired_artifact_paths",
        ):
            start = _VERIFIER_OUTPUT.get(code, _PRODUCER[step])
        else:
            # Live case 267b2f (registry_binding_missing at bind_demonstrations)
            # and every other content stop after verification re-author here.
            start = _PRODUCER.get(step)
        later = RESET_ORDER[_rank(start) :]
        reset = [key for key in entries if _part(key) in later]
    resets = [
        {
            "key": key,
            "attempts": int(entries[key].get("attempts") or 0),
            "error_type": entries[key].get("error_type"),
        }
        for key in reset
        if key.startswith("llm:")
    ]
    for key in reset:
        del entries[key]
    # (c) THE REGISTRY IS READ AS IT IS NOW (OM-6). Its snapshots are in no
    # prompt or contract hash, so a catalogue correction made after the
    # failure was bypassed on replay. Dropped on every retry that reaches
    # here (not beside an unknown dispatch, above); a completed call whose
    # request is unchanged still replays by its prompt hash.
    for key in [key for key in entries if key.startswith("registry:")]:
        del entries[key]
    return {**document, "entries": entries}, resets, start


CARRIED_FORWARD_KEY = "carried_forward_from_contract"


def carry_forward_for_new_contract(document: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """What a CONTRACT_CHANGED retry keeps: every completed call (OM-5, L-10, R1-02).

    Owner decision OM-5 (ledger/decisions.md, 2026-10-04): reuse every completed
    call whose own prompt hash is unchanged; re-buy only changed stages. The
    retry used to discard the whole checkpoint, so a deploy that touched one
    prompt re-bought every layer. A completed entry is keyed by its stage and
    `prompt_sha` (system, message, tool schema and name: call_ledger.prompt_sha),
    which IS the per-call contract: the new build replays an entry only when it
    issues the identical request, and a changed prompt or schema -- or a changed
    upstream answer inside a later prompt -- gets a new key and is bought.

    Kept: completed `llm:` entries and evidence snapshots (data keyed by their
    exact query). Dropped: unfinished records and their `retry:` claims (a
    retry resets them anyway), and registry snapshots, so the new build reads
    the catalogue it now ships (OM-6). The identity's hashes are cleared and
    re-stamped by the next claim (`_document`), which accepts such a document
    only when every other identity key still matches.
    """
    if not isinstance(document, dict):
        return None, []
    entries = document.get("entries") or {}
    kept = {
        key: value
        for key, value in entries.items()
        if (
            key.startswith("llm:")
            and isinstance(value, dict)
            and value.get("state") == "complete"
        )
        or key.startswith("evidence:")
    }
    identity = dict(document.get("identity") or {})
    previous = identity.get("contract_hash")
    identity.update(policy_hash=None, contract_hash=None, **{CARRIED_FORWARD_KEY: previous})
    return {**document, "identity": identity, "entries": kept}, sorted(
        key for key in kept if key.startswith("llm:")
    )


def minimum_retry_calls(document, *, error_code=None, progress_step=None) -> int:
    """Lower bound for a complete verified retry, never a new physical budget.

    A repair requires its independent recheck. Optional repairs and technical
    retries are not promised: this only refuses paths already unable to finish.
    """
    if (
        not isinstance(document, dict)
        or not isinstance(document.get("entries"), dict)
        or (error_code or "").strip().upper() == CheckpointContractChanged.code
    ):
        return 3
    planned, _, _ = reset_for_retry(document, error_code=error_code, progress_step=progress_step)
    entries = planned.get("entries") or {}
    primary = (
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    )
    missing = sum(
        not any(
            key.startswith(f"llm:{stage}:")
            and isinstance(value, dict)
            and value.get("state") == "complete"
            for key, value in entries.items()
        )
        for stage in primary
    )
    unfinished_stages = {
        key.split(":")[1]
        for key, value in (document.get("entries") or {}).items()
        if key.startswith("llm:") and isinstance(value, dict) and value.get("state") != "complete"
    }
    # Verification can contain distinct batches. A completed sibling is not
    # proof that a refused/pending batch needs no request on resume.
    unfinished_verifier_batches = sum(
        key.startswith("llm:verify_complete_artifact:")
        and isinstance(value, dict)
        and value.get("state") != "complete"
        for key, value in (document.get("entries") or {}).items()
    )
    missing = max(missing, unfinished_verifier_batches)
    if "repair_rejected_artifact_paths" in unfinished_stages:
        missing = max(missing, 2)
    elif "recheck_repaired_artifact_paths" in unfinished_stages:
        missing = max(missing, 1)
    return missing


def retry_fits_physical_budget(minimum_calls: int, recorded_calls: int) -> bool:
    """Whether a retry's minimum requests fit what the job's physical cap leaves.

    The cap is the shared `dispatch_budget.physical_call_cap`, the recorder's own,
    so this never refuses a retry the recorder would admit (B2B item 5).
    """
    from app.features.plan_generation.application.dispatch_budget import physical_call_cap

    cap = physical_call_cap(None)
    return minimum_calls <= max(0, cap - recorded_calls)


# ---------------------------------------------------------------------------
# ADOPTION: a new job for the same request reuses the dead job's paid answers.
# ---------------------------------------------------------------------------
# Register RC-1. A crash, a SIGKILL, a drain that ran out, or a cancel left a
# job failed with completed layers on its checkpoint. That job's identity
# includes its id, so the doctor's next Generate (a NEW job, the only path
# once Retry is refused for an unresolved dispatch) re-bought every completed
# call. A completed provider answer is a function of its exact request: the
# checkpoint key is the stage plus prompt_sha(system, user message, schema,
# tool), which carries no job id (call_ledger.prompt_sha). So a new job whose
# request reaches the same key may replay that answer exactly as a resumed
# claim of the dead job would have, and it is paid for once.
#
# What is adopted, and only this:
#   * from a FAILED or CANCELLED job of the same patient, clinic, doctor and
#     request_hash (the hash covers the case text, the language and the
#     patient-context snapshot), checkpointed under the same policy and
#     prompt/schema contract hashes;
#   * its COMPLETED llm entries that a doctor's Retry of that job would have
#     kept (reset_for_retry, applied to the checkpoint without its uncertain
#     dispatches: those answers were never received and are not reusable);
#   * each answer re-verified against its own schema and copied INTO this
#     job's checkpoint with its provenance (donor job and call id), because a
#     call_id reference is only ever resolved inside its own job.
# Evidence and registry snapshots are NOT adopted: they are free to re-read,
# and the registry may have changed. Anything that differs in the new run
# changes its prompt hash, so a stale answer is never matched.
ADOPTION_EVENT = "completed_calls_adopted"
_ADOPTABLE_DONOR_STATUSES = ("failed", "cancelled")
_ADOPTION_DONOR_SCAN = 5
_IDENTITY_KEYS = (
    "patient_id",
    "clinic_id",
    "doctor_id",
    "request_hash",
    "policy_hash",
    "contract",
    "contract_hash",
)


def _identity_matches(stored: Any, identity: dict[str, Any]) -> bool:
    if not isinstance(stored, dict):
        return False
    return all(stored.get(key) == identity.get(key) for key in _IDENTITY_KEYS)


def _bought_below_the_current_base_effort(stage: str, donor_effort: Any, provider: Any = None) -> bool:
    """True when the donor call's recorded effort ranks below this build's base effort for the stage."""
    from app.features.plan_generation.application.candidate_budget import EFFORTS, _BASE

    base = _BASE.get(stage)
    if base is None or base.thinking_effort not in EFFORTS:
        return False
    if donor_effort not in EFFORTS:
        # An effort-capable provider's answer whose effort was never recorded cannot
        # be shown to be this build's answer (Fable, FABLE-C34-PRE-AUDIT F4): it is
        # bought again. A provider that has no effort (the bench, the fixture, a
        # non-reasoning route) records none by design and is not judged by it
        # (host gate a2bc4d54: three worker adoption flows re-bought a complete
        # assessment because the rule read "unrecorded" as "below").
        return str(provider or "").strip().lower().startswith("anthropic")
    return EFFORTS.index(str(donor_effort)) < EFFORTS.index(base.thinking_effort)


def _adoptable_answer(db: Any, donor: Any, record: dict[str, Any]) -> dict[str, Any] | None:
    """The donor's verified answer for one completed entry, as an inline payload."""
    from app.features.plan_generation.application.llm_functions import answer_schema_violations
    from app.models.plan_generation_call import PlanGenerationCall

    schema = record.get("schema")
    if not isinstance(schema, dict) or not record.get("prompt_sha") or not record.get("stage"):
        return None
    if record.get("call_id") is not None:
        call = (
            db.query(PlanGenerationCall)
            .filter(
                PlanGenerationCall.id == record["call_id"],
                PlanGenerationCall.job_id == donor.id,
                PlanGenerationCall.stage == record["stage"],
                PlanGenerationCall.prompt_sha == record["prompt_sha"],
                PlanGenerationCall.outcome == "completed",
            )
            .one_or_none()
        )
        if call is None or not isinstance(call.response_json, dict):
            return None
        if _bought_below_the_current_base_effort(record["stage"], call.reasoning_effort, call.provider):
            # THE EFFORT THAT BOUGHT AN ANSWER IS PART OF WHAT IS ADOPTED (staging 2026-10-17
            # 15:11, jobs c7c1decf/522998e0: a run whose assessment base is medium adopted the
            # 11:35 jobs' effort-low assessments - prompt, schema and policy were identical;
            # Fable, FABLE-C28-AUDIT item 2). An answer bought at less than this build's base
            # effort for the stage is not this build's answer.
            logger.info("checkpoint_adoption_declined stage=%s donor_effort=%s", record["stage"], call.reasoning_effort)
            return None
        payload = {
            "tool_input": call.response_json,
            "model": call.model or "",
            "provider": call.provider,
        }
        call_id = int(call.id)
    else:
        inline = record.get("response")
        if not isinstance(inline, dict) or not isinstance(inline.get("tool_input"), dict):
            return None
        if _bought_below_the_current_base_effort(record["stage"], inline.get("reasoning_effort"), inline.get("provider")):
            # The inline response (written when the ledger row could not be) is
            # judged by the same effort bound as a stored row (Fable F4).
            logger.info("checkpoint_adoption_declined stage=%s donor_effort=%s", record["stage"], inline.get("reasoning_effort"))
            return None
        payload = {
            "tool_input": inline["tool_input"],
            "model": inline.get("model") or "",
            "provider": inline.get("provider"),
        }
        call_id = None
    if answer_schema_violations(record["stage"], payload["tool_input"], schema):
        return None
    adopted = {
        key: record[key]
        for key in ("attempts", "prompt_sha", "stage", "schema", "redispatched")
        if key in record
    }
    adopted.update(
        state="complete",
        response=payload,
        adopted_from={"job_id": str(donor.id), "call_id": call_id},
    )
    return adopted


def adoptable_entries(db: Any, row: Any, identity: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    """(donor job, {checkpoint key: adopted complete entry}) for a new job, or (None, {})."""
    from app.models.plan_generation_job import PlanGenerationJob

    if row.patient_id is None or not row.request_hash:
        return None, {}
    donors = (
        db.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.id != row.id,
            PlanGenerationJob.patient_id == row.patient_id,
            PlanGenerationJob.clinic_id == row.clinic_id,
            PlanGenerationJob.doctor_id == row.doctor_id,
            PlanGenerationJob.request_hash == row.request_hash,
            PlanGenerationJob.status.in_(_ADOPTABLE_DONOR_STATUSES),
            PlanGenerationJob.candidate_checkpoint_json.is_not(None),
        )
        .order_by(PlanGenerationJob.created_at.desc())
        .limit(_ADOPTION_DONOR_SCAN)
        .all()
    )
    for donor in donors:
        document = donor.candidate_checkpoint_json
        if not isinstance(document, dict) or not _identity_matches(
            document.get("identity"), identity
        ):
            continue
        entries = document.get("entries")
        if not isinstance(entries, dict):
            continue
        # The uncertain dispatches' answers never arrived; drop them before
        # asking what a Retry of the donor would have kept.
        settled = {
            key: value
            for key, value in entries.items()
            if not (
                key.startswith("llm:")
                and isinstance(value, dict)
                and value.get("state") in UNCERTAIN_STATES
            )
        }
        kept, _, _ = reset_for_retry(
            {**document, "entries": settled},
            error_code=donor.error_code,
            progress_step=donor.progress_step,
        )
        adopted: dict[str, Any] = {}
        for key, value in (kept.get("entries") or {}).items():
            if not key.startswith("llm:") or not isinstance(value, dict):
                continue
            if value.get("state") != "complete":
                continue
            answer = _adoptable_answer(db, donor, value)
            if answer is not None:
                adopted[key] = answer
        if adopted:
            return donor, adopted
    return None, {}


def adopt_completed_calls(db: Any, row: Any, identity: dict[str, Any]) -> list[str]:
    """Seed a new job's EMPTY checkpoint from a dead job's completed answers.

    Runs inside the claim's fenced, row-locked transaction; the caller commits.
    Returns the adopted keys. Records one technical event, no clinical text.
    """
    if row.candidate_checkpoint_json is not None:
        return []
    donor, adopted = adoptable_entries(db, row, identity)
    if not adopted:
        return []
    from app.models.plan_generation_event import PlanGenerationEvent

    row.candidate_checkpoint_json = {"identity": identity, "entries": adopted}
    db.add(
        PlanGenerationEvent(
            job_id=row.id,
            from_state=row.status,
            to_state=row.status,
            event_type=ADOPTION_EVENT,
            meta={
                "version": 1,
                "donor_job_id": str(donor.id),
                "donor_status": donor.status,
                "donor_error_code": donor.error_code,
                "adopted": [
                    {
                        "stage": value.get("stage"),
                        "prompt_sha": value.get("prompt_sha"),
                        "donor_call_id": value["adopted_from"]["call_id"],
                    }
                    for value in adopted.values()
                ],
            },
        )
    )
    return sorted(adopted)


class SqlCandidateCheckpoint:
    def __init__(self, *, subject: dict[str, Any], policy_hash: str, worker_id: str):
        self.subject = {
            key: subject[key] for key in ("job_id", "patient_id", "clinic_id", "doctor_id")
        }
        self.policy_hash = policy_hash
        self.worker_id = worker_id
        self.contract_hash = candidate_contract_hash()
        self._floor: int | None = None
        self._adoption_checked = False

    def _job(self, db: Any, *, lock: bool = True):
        from app.features.plan_generation.infrastructure.job_repo import claim_fence
        from app.models.plan_generation_job import PlanGenerationJob

        query = db.query(PlanGenerationJob).filter(
            PlanGenerationJob.id == self.subject["job_id"],
            PlanGenerationJob.patient_id == self.subject["patient_id"],
            PlanGenerationJob.clinic_id == self.subject["clinic_id"],
            PlanGenerationJob.doctor_id == self.subject["doctor_id"],
            PlanGenerationJob.status == "running",
            *claim_fence(self.subject["job_id"], self.worker_id),
        )
        # A write takes the job's row lock (the claim fence every reservation
        # also takes). A read is fenced but not locked (DB-2): it decides
        # nothing on its own -- every dispatch it leads to is fenced again by
        # the call recorder's reservation.
        row = (query.with_for_update() if lock else query).one_or_none()
        if row is None:
            # The claim's refusal, not a technical failure: the job was
            # re-claimed, requeued or cancelled, and the worker stops quietly.
            raise ClaimNotCurrentError(
                "The candidate checkpoint owner/worker lease is no longer valid."
            )
        return row

    def _identity(self, row: Any) -> dict[str, Any]:
        return {
            **self.subject,
            "policy_hash": self.policy_hash,
            "request_hash": row.request_hash,
            "contract": "candidate-checkpoint/v1",
            "contract_hash": self.contract_hash,
        }

    def _document(self, row: Any) -> dict[str, Any]:
        """The whole checkpoint document, identity-checked (whole-document readers)."""
        return self._checked(row, row.candidate_checkpoint_json)

    def _header(self, row: Any) -> dict[str, Any]:
        """The checkpoint HEADER, identity-checked. Entries live in their own rows
        (checkpoint_entries); a pre-v1155 header may still carry some (DB-2)."""
        return self._checked(row, row._checkpoint_header)

    def _checked(self, row: Any, doc: Any) -> dict[str, Any]:
        identity = self._identity(row)
        stored = (doc or {}).get("identity") or {}
        if doc is not None and CARRIED_FORWARD_KEY in stored:
            # A CONTRACT_CHANGED retry's carry-forward (OM-5): adopted under
            # this build's hashes when it is the same request and subject.
            if all(
                stored.get(key) == value
                for key, value in identity.items()
                if key not in ("policy_hash", "contract_hash")
            ):
                return {**doc, "identity": identity}
        if doc is not None and doc.get("identity") != identity:
            stored = doc.get("identity") or {}
            if all(
                stored.get(key) == value
                for key, value in identity.items()
                if key not in ("policy_hash", "contract_hash")
            ):
                raise CheckpointContractChanged(
                    "This generation was checkpointed under a prompt, schema or "
                    "policy version this build no longer runs."
                )
            raise CandidateRecoveryError(
                "The stored candidate checkpoint belongs to a different request or policy."
            )
        return doc or {"identity": identity, "entries": {}}

    async def _transaction(self, operation: Any, *, lock: bool = True) -> Any:
        def execute():
            from app.db.database import SessionLocal

            with SessionLocal() as db:
                # The first look at an empty checkpoint may adopt (a write).
                row = self._job(db, lock=lock or not self._adoption_checked)
                if not self._adoption_checked and row._checkpoint_header is None:
                    # The claim's first look at an empty checkpoint: reuse a
                    # dead job's paid answers for this same request (RC-1).
                    adopt_completed_calls(db, row, self._identity(row))
                document = self._header(row)
                result = operation(db, row, document)
                db.commit()
                self._adoption_checked = True
                return result

        # Each attempt opens its own session and commits last, so a retry
        # re-runs the whole unit. A blip used to fail the job as INVALID_JSON
        # (review F6).
        return await retry_db_outage(lambda: db_in_thread(execute), label="candidate_checkpoint")

    async def read(self, key: str) -> dict[str, Any] | None:
        from app.features.plan_generation.infrastructure.checkpoint_entries import read_entry

        # One entry row, one decryption; no row lock (DB-2).
        return await self._transaction(
            lambda db, row, doc: read_entry(db, row.id, doc, key), lock=False
        )

    def _episode_floor(self, db: Any) -> int:
        """The call floor of the job's latest manual retry (C2/C5 episode). A
        running claim's job cannot be retried, so it is read once per claim."""
        if self._floor is None:
            from app.features.plan_generation.application.generation_condition import (
                episode_call_floors,
            )

            self._floor = (episode_call_floors(db, self.subject["job_id"]) or [0])[-1]
        return self._floor

    async def write(self, key: str, value: dict[str, Any]) -> None:
        def write(db, row, doc):
            stored = value
            if value.get("state") == "pending":
                stored = {**value}
                if EPISODE_FLOOR_KEY not in value:
                    # A dispatch reconciles within the episode that made it.
                    stored[EPISODE_FLOOR_KEY] = self._episode_floor(db)
                if DISPATCH_FLOOR_KEY not in value:
                    # Read under this job's row lock, which every reservation
                    # takes too: this dispatch's own rows are all above it.
                    from sqlalchemy import func
                    from app.models.plan_generation_call import PlanGenerationCall

                    stored[DISPATCH_FLOOR_KEY] = int(
                        db.query(func.max(PlanGenerationCall.id))
                        .filter(PlanGenerationCall.job_id == self.subject["job_id"])
                        .scalar()
                        or 0
                    )
                if DISPATCH_CLAIM_KEY not in value:
                    stored[DISPATCH_CLAIM_KEY] = int(row.attempt_count or 0)
            from app.features.plan_generation.infrastructure.checkpoint_entries import write_entry

            if row._checkpoint_header is None:
                # The header once per job (identity); entries never rewrite it.
                row._checkpoint_header = {"identity": doc["identity"], "entries": {}}
            # One row written, one value encrypted (DB-2): the document was
            # decrypted, merged and re-encrypted whole at every stage.
            write_entry(db, row.id, key, stored)
            if value.get("state") == "complete" and isinstance(value.get("call_id"), int):
                # The stage accepted this answer as its result (LM-21: the call
                # ledger now says so), in the same transaction as the entry.
                from app.models.plan_generation_call import PlanGenerationCall

                db.query(PlanGenerationCall).filter(
                    PlanGenerationCall.id == value["call_id"],
                    PlanGenerationCall.job_id == self.subject["job_id"],
                ).update({"result_consumed": True}, synchronize_session=False)

        await self._transaction(write)

    async def reject_call(self, call_id: int) -> None:
        """A completed call whose answer the pipeline refused is failed work.

        `reconcile_canonical_job_usage` rewrites each usage row from this ledger
        (success = outcome == "completed"), so a refusal kept only in the spend
        ledger was undone at the end of every job and lost with a crashed claim.
        The row also stops being replayable (`_completed_call` wants "completed").
        """
        from app.models.plan_generation_call import PlanGenerationCall

        def reject(db, row, doc):
            db.query(PlanGenerationCall).filter(
                PlanGenerationCall.id == call_id,
                PlanGenerationCall.job_id == self.subject["job_id"],
            ).update(
                {"outcome": "rejected_output", "result_consumed": False},
                synchronize_session=False,
            )

        await self._transaction(reject)

    def _completed_call(self, db: Any, record: dict[str, Any]):
        return completed_receipt(
            db, self.subject["job_id"], record, current_floor=lambda: self._episode_floor(db)
        )

    async def reconcile(self, record: dict[str, Any]) -> dict[str, Any] | None:
        def find(db, row, doc):
            call = self._completed_call(db, record)
            return {**record, "state": "complete", "call_id": call.id} if call else None

        return await self._transaction(find, lock=False)

    async def dispatched(self, record: dict[str, Any]) -> bool:
        """Whether an unreconciled pending dispatch may have left the process.

        Read under this claim's fence. The claim that wrote the record could
        still be between `pending` and its reservation, so only an earlier
        claim's record, which can no longer reserve, is ever proven unsent.
        """

        def find(db, row, doc):
            writer = record.get(DISPATCH_CLAIM_KEY)
            if writer is not None and writer == int(row.attempt_count or 0):
                return True
            return dispatch_reserved(db, self.subject["job_id"], record)

        return await self._transaction(find, lock=False)

    async def completed(self, record: dict[str, Any], response: Any) -> dict[str, Any]:
        # When call-ledger recording failed, save the response here rather than
        # discard usable paid work. This fallback is encrypted in the job row.
        reference = await self.reconcile(record)
        if reference is not None:
            return reference
        payload = (
            asdict(response)
            if hasattr(response, "__dataclass_fields__")
            else {name: getattr(response, name, None) for name in LLMResponse.__dataclass_fields__}
        )
        # Technical timings belong to the original physical-call row, not a
        # replay artifact. Reusing paid output must not imply a fresh SDK call.
        payload.pop("provider_observation", None)
        # The effort the dispatch bought at travels with the inline response (Fable F4).
        payload["reasoning_effort"] = record.get("reasoning_effort")
        return {**record, "state": "complete", "response": payload}

    async def response(self, record: dict[str, Any]) -> LLMResponse:
        def load(db, row, doc):
            if record.get("call_id") is not None:
                call = self._completed_call(db, record)
                if call is None:
                    raise CandidateRecoveryError(
                        "The recorded completed response could not be verified."
                    )
                # Resumed from the ledger: this stage consumes the answer now.
                from app.models.plan_generation_call import PlanGenerationCall

                db.query(PlanGenerationCall).filter(
                    PlanGenerationCall.id == call.id,
                    PlanGenerationCall.job_id == self.subject["job_id"],
                ).update({"result_consumed": True}, synchronize_session=False)
                return {
                    "tool_input": call.response_json,
                    "model": call.model or "",
                    "provider": call.provider,
                }
            return record.get("response") or {}

        payload = await self._transaction(load, lock=False)
        if not isinstance(payload.get("tool_input"), dict):
            raise CandidateRecoveryError("The completed response checkpoint is invalid.")
        return LLMResponse(
            tool_input=payload["tool_input"],
            raw_text="",
            model=payload.get("model") or "",
            provider=payload.get("provider"),
            input_tokens=0,
            output_tokens=0,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            latency_ms=0,
            estimated_cost_usd=0.0,
            replayed=True,
        )


def reconciled_pending_document(
    db: Any, job_row: Any, *, policy_hash: str | None = None, never_sent: bool = False
) -> dict[str, Any] | None:
    """Read-only reconciliation for an authorized, transaction-locked retry.

    The caller owns authorization, patient/job locks and requeueing. This helper
    cannot create an approval, issue a provider request or change stored state.
    Every uncertain entry must have a schema-valid receipt from this exact job
    and episode under the current request, prompt and policy contract.

    With `never_sent`, an uncertain entry of a terminal job that has no
    reservation row was never dispatched: it becomes a known failure the retry
    resets (C5 branch a) and dispatches once. An entry whose call was reserved
    still needs its exact receipt; without one the job stays refused.
    """
    from copy import deepcopy
    from app.features.plan_generation.infrastructure.configured_policy import load_configured_policy

    try:
        current_hash = policy_hash if policy_hash is not None else load_configured_policy().policy_hash()
        checkpoint = SqlCandidateCheckpoint(subject={
            "job_id": job_row.id, "patient_id": job_row.patient_id,
            "clinic_id": job_row.clinic_id, "doctor_id": job_row.doctor_id,
        }, policy_hash=current_hash, worker_id="")
        document = deepcopy(checkpoint._document(job_row))
        entries = document.get("entries")
        if not isinstance(entries, dict):
            return None
        uncertain = [(key, value) for key, value in entries.items()
                     if key.startswith("llm:") and isinstance(value, dict)
                     and value.get("state") in {"pending", "interrupted"}]
        if not uncertain:
            return None
        for key, record in uncertain:
            if not isinstance(record.get("schema"), dict) or not record.get("prompt_sha") or not record.get("stage"):
                return None
            if not key.startswith("llm:" + record["stage"] + ":"):
                return None
            call = checkpoint._completed_call(db, record)
            if call is not None:
                entries[key] = {**record, "state": "complete", "call_id": call.id}
            elif (
                never_sent
                and job_row.status in TERMINAL_STATUSES
                and not dispatch_reserved(db, job_row.id, record)
            ):
                entries[key] = {
                    **record, "state": "failed", "error_type": NEVER_SENT_ERROR, "not_dispatched": True,
                }
            else:
                return None
        return document
    except (CandidateRecoveryError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        return None


def recoverable_pending_document(db: Any, job_row: Any, *, policy_hash: str | None = None) -> dict[str, Any] | None:
    """What a doctor's Retry of a job with uncertain dispatches resumes from, or None.

    Exact late receipts replay; dispatches proven never sent are reset and sent
    once. Any reserved call without its receipt keeps the job refused: its
    outcome is unknown and it is never sent again by this job.
    """
    return reconciled_pending_document(db, job_row, policy_hash=policy_hash, never_sent=True)


#: EvidenceQuery fields added after evidence checkpoints existed; left out of the key at their declared
#: default so a default question keeps the identity it had (5cb5baa added both and re-keyed every stored
#: checkpoint). A non-default value is keyed: a lifted scope or a label domain returns other articles.
EVIDENCE_IDENTITY_OMITTED_AT_DEFAULT = ("publication_scope", "safety_domain")


def evidence_checkpoint_key(query: Any) -> str:
    payload = asdict(query)
    for f in fields(query):
        if f.name in EVIDENCE_IDENTITY_OMITTED_AT_DEFAULT and payload.get(f.name) == f.default:
            del payload[f.name]
    return snapshot_key("evidence", payload)


class CheckpointEvidenceRetriever:
    def __init__(self, inner: Any, checkpoint: Any, *, job_deadline_monotonic: float | None = None):
        self._inner, self._checkpoint = inner, checkpoint
        self._job_deadline = job_deadline_monotonic
        self.query_audit: list[dict[str, Any]] = []

    async def answers_from_checkpoint(self, query: Any) -> bool:
        """True when `retrieve(query)` is read back from the checkpoint, no search."""
        return await self._checkpoint.read(evidence_checkpoint_key(query)) is not None

    async def record_gap(self, query: Any, row: dict[str, Any]) -> None:
        """Persist a question's external-evidence GAP as its answer.

        The pipeline answers a question whose source refused or stayed down
        with no articles and this row (application/evidence_gaps). Written like
        any answer, so a resumed attempt replays the same gap: the Call 2
        request is unchanged and its completed answer replays (no stage is
        bought twice). A new generation asks the source afresh.
        """
        entry = {"articles": [], "audit": [dict(row)]}
        self.query_audit.append(dict(row))
        await self._checkpoint.write(evidence_checkpoint_key(query), entry)

    async def retrieve(self, query: Any) -> list[EvidenceArticle]:
        key = evidence_checkpoint_key(query)
        entry = await self._checkpoint.read(key)
        if entry is None:
            # THIS CALL'S OWN ROWS, NOT A SLICE OF A SHARED LIST.
            #
            # This read `before = len(self._inner.query_audit)`, awaited the
            # search, and then sliced the cumulative list from `before`. The
            # pipeline dispatches these under `asyncio.gather` with
            # `_RETRIEVAL_CONCURRENCY = 3`, so three retrievals each captured
            # `before` as the same number and then took away the rows of every
            # retrieval that had finished before them:
            #
            #     A finishes -> [0:] = A            (A recorded once)
            #     B finishes -> [0:] = A + B        (A recorded again)
            #     C finishes -> [0:] = A + B + C    (A a third time)
            #
            # Live jobs 9294000b, 678e7d78 and 2a7c16da each reported about
            # three times the search rows they had searches, in exactly that
            # x3/x2/x1 shape, and job 2a7c16da's 13 summary rows carried only 6
            # distinct (duration_ms, pmids) pairs against a measured
            # `evidence_retrieval` of 4.5 s. I read that inflation as duplicate
            # PubMed queries and spent four rounds chasing it.
            with capture_call_audit() as rows:
                try:
                    articles = await read_within_lease(
                        lambda: self._inner.retrieve(query), self._job_deadline
                    )
                except BaseException:
                    # Failed searches are evidence about the retrieval
                    # operation, not cached zero-hit answers. Keep their audit
                    # on the current run while allowing an authorized later
                    # recovery to search. BaseException: the evidence deadline
                    # cancels the searches in flight, and a CancelledError
                    # dropped exactly the rows that explain the deadline.
                    self.query_audit.extend(rows)
                    raise
                entry = {
                    "articles": [asdict(article) for article in articles],
                    "audit": list(rows),
                }
            authorize = getattr(self._inner, "authorize_articles", None)
            if authorize is not None:
                try:
                    admitted = await read_within_lease(lambda: authorize(articles, storage=True), self._job_deadline)
                except BaseException:
                    # The search happened; its rows explain the gap/hold.
                    self.query_audit.extend(entry["audit"])
                    raise
                if admitted is not None:
                    # Only admitted records are checkpointed (owner order
                    # 2026-10-10): an excluded one is never replayed or cited.
                    articles = list(admitted)
                    entry["articles"] = [asdict(article) for article in articles]
            # Before the write, which can wait out an outage and be cancelled
            # there by the evidence deadline: the search itself finished.
            self.query_audit.extend(entry["audit"])
            await self._checkpoint.write(key, entry)
        else:
            # A REPLAY IS NOT A SEARCH, AND THE AUDIT MUST NOT SAY IT IS.
            #
            # This re-emitted the rows the FIRST search recorded, unmarked, so a
            # question answered from the checkpoint for free read exactly like a
            # question asked again over the network. It sent me after a
            # non-existent defect four times: I measured "23 PubMed searches for
            # 9 distinct queries" on live jobs, then 20/8, 28/10, 25/10, and
            # made three changes to the retriever's memo chasing duplicate
            # network calls that were never made.
            #
            # PROOF, staging job 2a7c16da (build 7dc06fb, 2026-09-07):
            # 13 retrieval_summary rows carrying only 6 distinct
            # (duration_ms, pmids) pairs — three of them identical to three
            # decimal places at 1875.405 ms — while the run's own clock recorded
            # `evidence_retrieval = 4.528s` against 24.38 s of summed audit
            # durations. Three rows with the same sub-millisecond duration are
            # not three network calls.
            #
            # The rows still travel, because what the checkpoint answered is
            # part of the record. They are stamped, so a reader can count the
            # searches that actually happened.
            self.query_audit.extend({**row, "checkpoint_replay": True} for row in entry["audit"])
        articles = [
            EvidenceArticle(**{**row, "query_ids": tuple(row.get("query_ids", ()))})
            for row in entry["articles"]
        ]
        authorize = getattr(self._inner, "authorize_articles", None)
        if authorize is not None:
            admitted = await read_within_lease(lambda: authorize(articles), self._job_deadline)
            if admitted is not None:
                articles = list(admitted)
        return articles


class CheckpointExerciseRepo:
    def __init__(self, inner: Any, checkpoint: Any, *, job_deadline_monotonic: float | None = None):
        self._inner, self._checkpoint = inner, checkpoint
        self._job_deadline = job_deadline_monotonic

    async def pool_for(self, **kwargs: Any) -> list[RegistryExercise]:
        key = snapshot_key("registry", kwargs)
        entry = await self._checkpoint.read(key)
        if entry is None:
            rows = await read_within_lease(
                lambda: self._inner.pool_for(**kwargs), self._job_deadline
            )
            entry = {"exercises": [asdict(row) for row in rows]}
            observed = getattr(rows, "functional_targeting", None)
            if observed is not None:
                entry["functional_targeting"] = observed
            await self._checkpoint.write(key, entry)
        return RegistryPool(
            [RegistryExercise(**row) for row in entry["exercises"]],
            functional_targeting=entry.get("functional_targeting"),
        )

    async def registry_by_need(self, **kwargs: Any) -> dict[str, Any]:
        """Per-need retrieval, checkpointed like the pool (SPEC-ORCHESTRATOR).

        A resumed attempt replays the candidates it already offered, so its
        Call 2 request (and prompt hash) is unchanged and no query embedding is
        bought twice. A `registry:` snapshot, so a doctor's retry reads the
        registry as it is then (OM-6), exactly like the pool.
        """
        key = snapshot_key("registry", {"by_need": kwargs})
        entry = await self._checkpoint.read(key)
        replayed = entry is not None
        if entry is None:
            found = await read_within_lease(
                lambda: self._inner.registry_by_need(**kwargs), self._job_deadline
            )
            entry = {
                "needs": found["needs"],
                "exercises": [asdict(row) for row in found["exercises"]],
                "audit": found.get("audit") or {},
            }
            await self._checkpoint.write(key, entry)
        return {
            "needs": entry["needs"],
            "exercises": [RegistryExercise(**row) for row in entry["exercises"]],
            "audit": {**(entry.get("audit") or {}), "checkpoint_replay": replayed},
        }

    async def lookup_assets(self, requests):
        from app.features.plan_generation.application.registry_assets import AssetLookup, ASSET_DISCOVERY_CONTRACT_VERSION
        key = snapshot_key("registry_assets", {"contract": ASSET_DISCOVERY_CONTRACT_VERSION,
                                             "requests": [r.public_query() for r in requests]})
        entry = await self._checkpoint.read(key)
        if entry is None:
            lookup = getattr(self._inner, "lookup_assets", None)
            if lookup is None:
                return [AssetLookup(r.request_id, "NOT_CONFIGURED", "none", detail="asset_lookup_unavailable") for r in requests]
            rows = await read_within_lease(lambda: lookup(requests), self._job_deadline)
            authorize = getattr(self._inner, "authorize_asset_receipts", None)
            if authorize is not None:
                await read_within_lease(lambda: authorize(rows), self._job_deadline)
            entry = {"receipts": [row.to_dict() for row in rows]}
            await self._checkpoint.write(key, entry)
        rows = [AssetLookup(**{**row, "assets": tuple(row.get("assets") or []),
                              "source_requests": tuple(row.get("source_requests") or [])}) for row in entry["receipts"]]
        authorize = getattr(self._inner, "authorize_asset_receipts", None)
        if authorize is not None:
            await read_within_lease(lambda: authorize(rows), self._job_deadline)
        return rows

    async def vocabulary(self) -> RegistryVocabulary:
        key = "registry:vocabulary"
        entry = await self._checkpoint.read(key)
        if entry is None:
            vocabulary = await read_within_lease(self._inner.vocabulary, self._job_deadline)
            entry = vocabulary._asdict()
            await self._checkpoint.write(key, entry)
        return RegistryVocabulary(**{key: tuple(value) for key, value in entry.items()})

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
