"""Encrypted, tenant/lease-bound checkpoints for the three-layer candidate.

Each write commits before the next external operation. Existing encrypted call
ledger bodies are referenced instead of duplicated. Evidence and registry
snapshots keep resumed author/verifier prompts stable, including empty results.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from typing import Any

from app.core.db_retry import retry_db_outage
from app.core.db_thread import db_in_thread
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryError
from app.features.plan_generation.application.dispatch_budget import read_within_lease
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
    # This backend substage judges the completed author's body before calling
    # the verifier. A retry must not replay the same refused author response.
    "validate_prescriptions": LOGICAL_CALL_2,
    "verify_complete_artifact": LOGICAL_CALL_2,
    "repair_rejected_artifact_paths": LOGICAL_CALL_2,
    "recheck_repaired_artifact_paths": LOGICAL_CALL_2,
}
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
    from app.features.plan_generation.policy.failure_policy import schema_violations

    query = db.query(PlanGenerationCall).filter(
        PlanGenerationCall.job_id == job_id,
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
    if schema_violations(row.response_json, record["schema"]):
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
        elif step == "bind_demonstrations" and code == (
            "CANDIDATE_TECHNICAL_FAILURE:REGISTRY_BINDING_MISSING"
        ):
            # Live case 267b2f: completed repair abstained on every canonical
            # exercise. Replaying those completed outputs reproduces the same
            # final content refusal. This is not a transient binding/DB outage.
            start = LOGICAL_CALL_2
        elif step in (
            "verify_complete_artifact",
            "repair_rejected_artifact_paths",
            "recheck_repaired_artifact_paths",
        ):
            start = _VERIFIER_OUTPUT.get(code, _PRODUCER[step])
        else:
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
    return {**document, "entries": entries}, resets, start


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
    from app.features.plan_generation.application.dispatch_budget import MAX_PHYSICAL_CALLS_PER_JOB

    return minimum_calls <= max(0, MAX_PHYSICAL_CALLS_PER_JOB - recorded_calls)


class SqlCandidateCheckpoint:
    def __init__(self, *, subject: dict[str, Any], policy_hash: str, worker_id: str):
        self.subject = {
            key: subject[key] for key in ("job_id", "patient_id", "clinic_id", "doctor_id")
        }
        self.policy_hash = policy_hash
        self.worker_id = worker_id
        self.contract_hash = candidate_contract_hash()
        self._floor: int | None = None

    def _job(self, db: Any):
        from app.features.plan_generation.infrastructure.job_repo import claim_fence
        from app.models.plan_generation_job import PlanGenerationJob

        row = (
            db.query(PlanGenerationJob)
            .filter(
                PlanGenerationJob.id == self.subject["job_id"],
                PlanGenerationJob.patient_id == self.subject["patient_id"],
                PlanGenerationJob.clinic_id == self.subject["clinic_id"],
                PlanGenerationJob.doctor_id == self.subject["doctor_id"],
                PlanGenerationJob.status == "running",
                *claim_fence(self.subject["job_id"], self.worker_id),
            )
            .with_for_update()
            .one_or_none()
        )
        if row is None:
            # The claim's refusal, not a technical failure: the job was
            # re-claimed, requeued or cancelled, and the worker stops quietly.
            raise ClaimNotCurrentError(
                "The candidate checkpoint owner/worker lease is no longer valid."
            )
        return row

    def _document(self, row: Any) -> dict[str, Any]:
        identity = {
            **self.subject,
            "policy_hash": self.policy_hash,
            "request_hash": row.request_hash,
            "contract": "candidate-checkpoint/v1",
            "contract_hash": self.contract_hash,
        }
        doc = row.candidate_checkpoint_json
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

    async def _transaction(self, operation: Any) -> Any:
        def execute():
            from app.db.database import SessionLocal

            with SessionLocal() as db:
                row = self._job(db)
                document = self._document(row)
                result = operation(db, row, document)
                db.commit()
                return result

        # Each attempt opens its own session and commits last, so a retry
        # re-runs the whole unit. A blip used to fail the job as INVALID_JSON
        # (review F6).
        return await retry_db_outage(lambda: db_in_thread(execute), label="candidate_checkpoint")

    async def read(self, key: str) -> dict[str, Any] | None:
        return await self._transaction(lambda db, row, doc: doc["entries"].get(key))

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
            row.candidate_checkpoint_json = {
                **doc,
                "entries": {**doc["entries"], key: stored},
            }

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
            ).update({"outcome": "rejected_output"}, synchronize_session=False)

        await self._transaction(reject)

    def _completed_call(self, db: Any, record: dict[str, Any]):
        return completed_receipt(
            db, self.subject["job_id"], record, current_floor=lambda: self._episode_floor(db)
        )

    async def reconcile(self, record: dict[str, Any]) -> dict[str, Any] | None:
        def find(db, row, doc):
            call = self._completed_call(db, record)
            return {**record, "state": "complete", "call_id": call.id} if call else None

        return await self._transaction(find)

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

        return await self._transaction(find)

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
        return {**record, "state": "complete", "response": payload}

    async def response(self, record: dict[str, Any]) -> LLMResponse:
        def load(db, row, doc):
            if record.get("call_id") is not None:
                call = self._completed_call(db, record)
                if call is None:
                    raise CandidateRecoveryError(
                        "The recorded completed response could not be verified."
                    )
                return {
                    "tool_input": call.response_json,
                    "model": call.model or "",
                    "provider": call.provider,
                }
            return record.get("response") or {}

        payload = await self._transaction(load)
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


class CheckpointEvidenceRetriever:
    def __init__(self, inner: Any, checkpoint: Any, *, job_deadline_monotonic: float | None = None):
        self._inner, self._checkpoint = inner, checkpoint
        self._job_deadline = job_deadline_monotonic
        self.query_audit: list[dict[str, Any]] = []

    async def retrieve(self, query: Any) -> list[EvidenceArticle]:
        key = snapshot_key("evidence", asdict(query))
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
        return [
            EvidenceArticle(**{**row, "query_ids": tuple(row.get("query_ids", ()))})
            for row in entry["articles"]
        ]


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
