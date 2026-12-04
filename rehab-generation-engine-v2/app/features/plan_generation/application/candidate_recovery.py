"""Bounded technical recovery within the existing three logical layers.

No semantic summary, clinical repair, or safety relaxation happens here. A
completed stage is reusable only inside the exact durable request checkpoint.
An interrupted pending dispatch has an unknown vendor outcome: automatic
resumption must not buy it again. Transport recovery after a known failure is
bounded and persisted, including across worker restarts.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import replace
from typing import Any

from app.features.plan_generation.application import spend_ledger
from app.features.plan_generation.application.call_ledger import prompt_sha
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.domain.errors import (
    ContextOverflowError,
    DegenerateOutputError,
    LLMUpstreamError,
    LLMPostprocessingError,
    LLMTimeoutError,
    ToolCallMissingError,
)
from app.services.llm_error_classifier import classify_provider_failure
from app.features.plan_generation.application.dispatch_budget import (
    MIN_PROVIDER_CALL_SECONDS,
    assert_dispatch_budget,
    bind_to_generation_deadline,
    generation_seconds_remaining,
    routed_leaf_ceiling_seconds,
    stage_seconds_available,
)
from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
    _jittered,
    is_rate_limited,
    retry_after_seconds,
)

logger = logging.getLogger(__name__)


class CandidateRecoveryError(LLMUpstreamError):
    code = "CANDIDATE_RECOVERY_EXHAUSTED"


class PendingDispatchUnresolved(CandidateRecoveryError):
    code = "CANDIDATE_DISPATCH_UNRESOLVED"
    # Raised before anything is sent: the uncertain call is the earlier
    # attempt's, already reserved and recorded on its own call row.
    physical_call = False


# Why a persisted failure may not be dispatched again, by retry_refused_reason.
_REFUSED = {
    "LOCAL_RUNTIME_FAILURE": (
        "A persisted local runtime failure requires operator repair; automatic redispatch is refused."
    ),
    "STAGE_RETRY_SPENT": (
        "The one technical retry of this layer (C2) was spent by another call of the "
        "same stage; automatic redispatch is refused."
    ),
    "IDENTICAL_REQUEST": (
        "The failed request could only be re-sent unchanged, which reproduces the failure; "
        "automatic redispatch is refused."
    ),
}


def lossless_request(request: LLMRequest) -> LLMRequest:
    """Compact only JSON serialization whitespace; every value stays equal.

    Free prose, ordering of arrays, all string bytes, tail facts and medication
    doses are untouched. Never substitute a model-authored summary.
    """
    try:
        value = json.loads(request.user_message)
    except (ValueError, TypeError):
        return request
    compact = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if len(compact) >= len(request.user_message):
        return request
    return replace(request, user_message=compact)


def recovery_request(
    request: LLMRequest, attempt: int, *, output_floor: int | None = None
) -> LLMRequest:
    """Change the failed work envelope, retaining its exact clinical content.

    THE TIER NEVER CHANGES (program contract C2). Escalating economy/balanced to
    frontier after a malformed or truncated reply bought a slower, dearer model
    for a capacity fault: frontier deliberates longer on the same work (staging
    jobs 2c1ae9d7 and 4606d4d4 timed out again at 300 s with zero output). A
    retry may change only the envelope: a non-decreasing output ceiling and a
    longer deadline, never past the routed leaf's ceiling, which is the attempt
    deadline itself (dispatch_budget.routed_leaf_ceiling_seconds), and always
    cut again at dispatch to what remains of the attempt.

    `output_floor` is the visible ceiling a truncated answer is re-bought with:
    the model's stated output limit (OM-4), never less than the growth below.
    """
    raised = replace(
        lossless_request(request),
        # The legacy growth cap is not a cap on a larger allowance already
        # admitted by the stage budget. Calls 308/309 reduced 37,847 to 32,768
        # on recovery. Preserve that allowance; adapter/model caps still apply.
        max_output_tokens=max(
            request.max_output_tokens,
            min(
                32768,
                max(
                    request.max_output_tokens + 1024,
                    int(request.max_output_tokens * (1 + 0.35 * attempt)),
                ),
            ),
        ),
        deadline_s=min(
            routed_leaf_ceiling_seconds(),
            max(30.0, float(request.deadline_s or 120) * (1 + 0.25 * attempt)),
        ),
    )
    if output_floor and int(output_floor) > raised.max_output_tokens:
        raised = replace(raised, max_output_tokens=int(output_floor))
    return raised


def truncation_retry_floor(exc: BaseException) -> int | None:
    """The visible ceiling that reaches the model's stated output limit, or None.

    The adapter states, on its LLM_TRUNCATED error, the reasoning-inclusive
    ceiling it used and the model's stated limit (`output_ceiling`,
    `model_output_limit`); the visible allowance is half the wire ceiling
    (openai_provider: wire = visible x 2, capped at the model limit).
    """
    limit = getattr(exc, "model_output_limit", None)
    if getattr(exc, "code", None) != "LLM_TRUNCATED" or not isinstance(limit, int) or limit <= 0:
        return None
    return -(-limit // 2)


def truncated_at_its_limit(exc: BaseException) -> bool:
    """A truncation whose ceiling already was the model's stated limit."""
    limit = getattr(exc, "model_output_limit", None)
    used = getattr(exc, "output_ceiling", None)
    return (
        getattr(exc, "code", None) == "LLM_TRUNCATED"
        and isinstance(limit, int)
        and isinstance(used, int)
        and used >= limit
    )


def _local_runtime_failure(exc: BaseException) -> bool:
    """Typed local faults cannot be repaired by another paid model response."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and len(seen) < 8 and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (LLMPostprocessingError, ImportError)):
            return True
        current = current.__cause__ or current.__context__
    return False


def _accepted_timeout_outcome_unknown(exc: BaseException) -> bool:
    """A nonterminal accepted stream is not a failed, safely repeatable call.

    Follow wrapped exceptions because the recorder preserves provider observations
    but callers may introduce another typed error boundary. Missing observations
    do not prove acceptance; legacy transport recovery remains separately bounded.
    """
    if not isinstance(exc, (TimeoutError, LLMTimeoutError)):
        return False
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(seen) < 8:
        seen.add(id(current))
        observation = getattr(current, "provider_observation", None)
        if isinstance(observation, dict):
            accepted = bool(
                observation.get("provider_request_id")
                or observation.get("stream_opened")
                or observation.get("stream_output_chars")
                or observation.get("stream_output_deltas")
            )
            if accepted and observation.get("stream_end") not in {"completed", "failed", "incomplete"}:
                return True
        current = current.__cause__ or current.__context__
    return False


def _recoverable(exc: BaseException) -> bool:
    if _local_runtime_failure(exc):
        return False
    if isinstance(exc, ContextOverflowError):
        return False  # adapter already attempted lossless compaction, unbilled
    if isinstance(exc, (TimeoutError, LLMTimeoutError, ToolCallMissingError)):
        return True
    if isinstance(exc, LLMUpstreamError):
        return False  # a configured chain already exhausted its own recovery
    disposition = classify_provider_failure(exc)
    # A rate limit (429, or an "overloaded" 5xx that reads the same way) belongs
    # to the leg's own RateLimitRetryLLMProvider, which has already spent this
    # layer's one retry on it. Do not multiply that bounded retry budget by
    # nesting another identical scope here.
    return (
        bool(disposition.failover)
        and not is_rate_limited(exc)
        and str(getattr(disposition, "kind", "")).lower().endswith("transient_unavailable")
    )


def degenerate_retry_funded(exc: BaseException, req: LLMRequest) -> bool:
    """Whether what remains of the generation deadline can fund re-issuing a
    call whose streamed answer degenerated (DegenerateOutputError).

    The re-issue repeats the failed attempt's work up to the point it
    degenerated, so the remainder must cover at least the seconds that attempt
    ran, and never less than the smallest call the pipeline buys at all.
    Without a generation deadline there is nothing to fund it from but the
    request's own envelope, which the retry recomputes as for any retry.
    """
    remaining = generation_seconds_remaining(req.generation_deadline_monotonic)
    if remaining is None:
        return True
    needed = max(float(MIN_PROVIDER_CALL_SECONDS), float(getattr(exc, "elapsed_s", 0.0) or 0.0))
    return remaining >= needed


class CandidateRecoveryProvider:
    # EXACTLY ONE ATTEMPT (owner, 2026-10-09: no retries of any kind). A failed,
    # timed-out, truncated or malformed answer is the stage's one call; the job
    # ends with its cause (doctor_draft). Checkpoint replay and the resumption of
    # a reservation nothing was sent for are not retries and still apply.
    MAX_ATTEMPTS = 1

    def __init__(
        self,
        inner: Any,
        checkpoint: Any = None,
        *,
        sleep: Any = asyncio.sleep,
        job_deadline_monotonic: float | None = None,
        generation_deadline_monotonic: float | None = None,
    ):
        self._inner = inner
        self._checkpoint = checkpoint
        self._sleep = sleep
        self._job_deadline = job_deadline_monotonic
        self._generation_deadline = generation_deadline_monotonic
        # C2 allows one technical retry per STAGE, not per call key: concurrent
        # verification batches have different prompts but share the layer's one.
        # stage -> the call key that owns it, persisted under "retry:<stage>" and
        # checked before every retry dispatch, in-process or resumed.
        self._retry_owner: dict[str, str] = {}

    async def _owns_stage_retry(self, stage: str, key: str) -> bool:
        """Whether this call key holds its layer's one technical retry (C2)."""
        claim = await self._checkpoint.read("retry:" + stage) if self._checkpoint else None
        # setdefault runs with no await after the read, so of two concurrent
        # batches exactly one becomes the owner.
        owner = self._retry_owner.setdefault(stage, (claim or {}).get("key") or key)
        if owner == key and self._checkpoint and claim is None:
            await self._checkpoint.write("retry:" + stage, {"key": key})
        return owner == key

    async def _reject(self, req: LLMRequest, response: Any) -> None:
        """A billed answer this layer refused is failed paid work, on its own row.

        The spend ledger feeds the job's usage rows; the call ledger is what the
        canonical usage replay rewrites them from, so both must say so.
        """
        call_id = getattr(response, "physical_call_id", None)
        spend_ledger.mark_rejected(stage=req.generation_stage, physical_call_id=call_id)
        reject_call = getattr(self._checkpoint, "reject_call", None)
        if reject_call is not None and call_id is not None:
            try:
                await reject_call(call_id)
            except Exception as exc:  # noqa: BLE001 - bookkeeping never replaces the failure
                # A displaced claim is still stopped by the next fenced checkpoint call.
                logger.warning(
                    "candidate_reject_call_failed call_id=%s error=%s",
                    call_id,
                    type(exc).__name__,
                )

    async def answers_from_checkpoint(self, request: LLMRequest) -> bool:
        """True when `call_with_tool(request)` returns a completed, checkpointed
        answer: a replay, which no deadline or spend bound may refuse."""
        if not self._checkpoint:
            return False
        key = "llm:" + str(request.generation_stage) + ":" + prompt_sha(request)
        state = await self._checkpoint.read(key)
        if not state:
            return False
        if state.get("state") == "complete":
            return True
        # The same non-dispatch path call_with_tool takes: a response that
        # reached the ledger before the process died, after dispatch but before
        # checkpoint completion, is reconciled without another provider call
        # (adversarial review 2026-10-09: only "complete" was recognised here,
        # so the deadline gate discarded that paid answer).
        if state.get("state") in {"pending", "interrupted"}:
            return await self._checkpoint.reconcile(state) is not None
        return False

    async def call_with_tool(self, request: LLMRequest) -> Any:
        stage = str(request.generation_stage)
        key = "llm:" + stage + ":" + prompt_sha(request)
        state = await self._checkpoint.read(key) if self._checkpoint else None
        if state and state.get("state") == "failed" and state.get("retry_refused"):
            raise CandidateRecoveryError(
                _REFUSED.get(
                    state.get("retry_refused_reason"),
                    "The persisted recovery cannot improve its failed transport budget.",
                )
            )
        if state and state.get("state") == "complete":
            return replace(
                await self._checkpoint.response(state),
                technical_recovery_attempts=max(0, int(state.get("attempts", 1)) - 1),
            )
        if state and state.get("state") in {"pending", "interrupted"}:
            # A response can have reached the ledger just before the process
            # died, after dispatch but before checkpoint completion.
            recovered = await self._checkpoint.reconcile(state)
            if recovered is not None:
                await self._checkpoint.write(key, recovered)
                return replace(
                    await self._checkpoint.response(recovered),
                    technical_recovery_attempts=max(0, int(recovered.get("attempts", 1)) - 1),
                )
            # Absence of a receipt is not evidence that the provider did no
            # paid work. Preserve this checkpoint and all completed layers so
            # a later durable receipt can reconcile without another dispatch.
            # Historical "interrupted" entries were written before an unsafe
            # automatic redispatch; they have the same uncertain outcome.
            dispatched = getattr(self._checkpoint, "dispatched", None)
            if dispatched is None or await dispatched(state):
                raise PendingDispatchUnresolved(
                    "A previous provider dispatch has no confirmed result. Its checkpoint "
                    "is retained; operator reconciliation is required before repeating paid work."
                )
            # ...but absence of a RESERVATION is evidence that nothing was sent:
            # the recording leaf reserves every physical call, fenced on its
            # claim, before the request leaves ("No row, no dispatch"). An
            # earlier claim stopped between `pending` and that reservation, so
            # this attempt never began and is made now, once (audit C, R5-02).
            logger.info(
                "candidate_pending_never_dispatched_resumed stage=%s attempts=%s",
                stage,
                state.get("attempts"),
            )
            state = {**state, "attempts": max(0, int(state.get("attempts", 1)) - 1)}
        attempts = int((state or {}).get("attempts", 0))
        max_attempts = min(self.MAX_ATTEMPTS, max(1, request.technical_attempt_limit))
        last: BaseException | None = None
        # The truncation retry's ceiling, carried in-process and across a resume.
        output_floor = (state or {}).get("retry_output_floor")
        for index in range(attempts, max_attempts):
            resumed_retry = index > 0 and index == attempts
            if resumed_retry and not await self._owns_stage_retry(stage, key):
                # A resumed recovery attempt is a retry too (C2): another call
                # of this layer already owns the stage's one.
                refused = {
                    **state,
                    "state": "failed",
                    "retry_refused": True,
                    "retry_refused_reason": "STAGE_RETRY_SPENT",
                }
                if self._checkpoint:
                    await self._checkpoint.write(key, refused)
                raise CandidateRecoveryError(_REFUSED["STAGE_RETRY_SPENT"])
            req = (
                lossless_request(request)
                if index == 0
                else recovery_request(request, index, output_floor=output_floor)
            )
            req = replace(req, job_deadline_monotonic=self._job_deadline)
            if req.generation_deadline_monotonic is None and self._generation_deadline is not None:
                req = replace(req, generation_deadline_monotonic=self._generation_deadline)
            # EVERY ATTEMPT, THE RETRY INCLUDED, GETS WHAT REMAINS OF THE ONE
            # GENERATION DEADLINE and never more; a call the remainder cannot
            # fund is refused here, before a checkpoint can become pending.
            try:
                req = bind_to_generation_deadline(req)
            except Exception as exc:
                if last is not None:
                    raise exc from last
                raise
            assert_dispatch_budget(req)  # Before a checkpoint can become pending.
            record = {
                "state": "pending",
                "attempts": index + 1,
                "prompt_sha": prompt_sha(req),
                "stage": req.generation_stage,
                "schema": req.tool_schema,
                # The effort this dispatch buys at: the inline response (written when the
                # ledger row could not be) is judged by it on adoption (Fable F4).
                "reasoning_effort": req.thinking_effort,
            }
            if int((state or {}).get("redispatched", 0)):
                # Kept on every later record so the run can state that a worker
                # or platform restart was recovered rather than lost.
                record["redispatched"] = int(state["redispatched"])
            if self._checkpoint:
                await self._checkpoint.write(key, record)
            try:
                response = await self._inner.call_with_tool(req)
                from app.features.plan_generation.application.llm_functions import (
                    answer_schema_violations,
                    current_answer,
                )

                payload = getattr(response, "tool_input", None)
                if isinstance(payload, dict):
                    # Keys the author contract retired or the server owns
                    # (HX B-09 / L-17) are dropped before grading: an answer
                    # recorded before the change still carries them.
                    current = current_answer(req.generation_stage, payload)
                    if current != payload:
                        payload = current
                        response = replace(response, tool_input=current)
                if getattr(response, "truncated", False):
                    raise ToolCallMissingError(
                        "The structured response was truncated.", code="LLM_TRUNCATED"
                    )
                if not isinstance(payload, dict):
                    await self._reject(req, response)
                    raise ToolCallMissingError("The structured response was absent.")
                if answer_schema_violations(req.generation_stage, payload, req.tool_schema):
                    await self._reject(req, response)
                    raise ToolCallMissingError(
                        "The structured response did not satisfy its required schema."
                    )
            except asyncio.CancelledError:
                raise  # persist pending; cancellation is not proof of no billing
            except Exception as exc:
                if getattr(exc, "code", None) == "CANDIDATE_JOB_BUDGET_BOUNDARY":
                    # A nested physical-leg/backoff guard can refuse after our
                    # checkpoint was made pending. It is a durable local pause,
                    # not a failed model envelope: resume the same attempt and
                    # tier under a fresh lease. Any earlier failed physical legs
                    # remain recorded separately by their durable call IDs.
                    record.update(state="deferred_at_budget_boundary", attempts=index)
                    if self._checkpoint:
                        await self._checkpoint.write(key, record)
                    raise
                if _accepted_timeout_outcome_unknown(exc):
                    # Use the same pending checkpoint as restart recovery. A
                    # durable late receipt can be adopted; no fresh paid call
                    # may replace an accepted request with an unknown outcome.
                    record.update(state="pending", outcome_unknown=True,
                                  error_type=type(exc).__name__)
                    if self._checkpoint:
                        await self._checkpoint.write(key, record)
                        recovered = await self._checkpoint.reconcile(record)
                        if recovered is not None:
                            await self._checkpoint.write(key, recovered)
                            return replace(
                                await self._checkpoint.response(recovered),
                                technical_recovery_attempts=index,
                            )
                    raise PendingDispatchUnresolved(
                        "An accepted provider request has no confirmed result. "
                        "Reconciliation is required before repeating paid work."
                    ) from exc
                last = exc
                record.update(state="failed", error_type=type(exc).__name__)
                if _local_runtime_failure(exc):
                    record.update(retry_refused=True, retry_refused_reason="LOCAL_RUNTIME_FAILURE")
                if isinstance(exc, (TimeoutError, LLMTimeoutError)):
                    next_deadline = recovery_request(request, index + 1).deadline_s
                    remaining = generation_seconds_remaining(req.generation_deadline_monotonic)
                    if remaining is not None:
                        # A retry can only have what the attempt has left for
                        # this stage once the later stages' reserves are kept.
                        next_deadline = min(
                            float(next_deadline or 0),
                            stage_seconds_available(req.generation_stage, remaining),
                        )
                    if getattr(exc, "deadline_ceiling_reached", False) or float(
                        next_deadline or 0
                    ) <= float(req.deadline_s or 0):
                        # Keep the configured provider and absolute resource
                        # ceilings. A timeout with no larger effective budget
                        # cannot be repaired by buying the same transport again.
                        record["retry_refused"] = True
                # A TRUNCATED OR REFUSED ANSWER IS RE-BOUGHT ONLY WITH A CHANGED
                # REQUEST (owner decision OM-4, R1-03, R2-01, B§1/C3, C-C7(c)). The
                # retry after LLM_TRUNCATED carries the output ceiling raised to
                # the model's stated limit; a truncation already at that limit,
                # or any retry that would re-send the identical request (same
                # prompt, ceiling and deadline), is refused: an identical request
                # reproduces the failure (14 staging truncations, $2.88, 16-41k
                # ceilings exhausted). A second truncation ends the stage typed.
                floor = truncation_retry_floor(exc)
                if floor is not None:
                    record["retry_output_floor"] = output_floor = floor
                if truncated_at_its_limit(exc):
                    record.update(retry_refused=True, retry_refused_reason="IDENTICAL_REQUEST")
                elif not isinstance(exc, (TimeoutError, LLMTimeoutError)):
                    following = recovery_request(request, index + 1, output_floor=floor)
                    if (prompt_sha(following), following.max_output_tokens) == (
                        prompt_sha(req), req.max_output_tokens
                    ):
                        record.update(retry_refused=True, retry_refused_reason="IDENTICAL_REQUEST")
                if isinstance(exc, DegenerateOutputError) and not degenerate_retry_funded(
                    exc, req
                ):
                    # The same call re-issued must at least repeat what the
                    # degenerate attempt did before it degenerated (its
                    # reasoning and the answer's opening). A remainder that
                    # cannot cover that cannot buy a complete answer, so the
                    # degenerate output is reported as it is, unretried.
                    record["retry_refused"] = True
                retry = (
                    not record.get("retry_refused")
                    and _recoverable(exc)
                    and index + 1 < max_attempts
                )
                if retry and not await self._owns_stage_retry(stage, key):
                    # Another batch of this layer spent it; this one surfaces its own failure.
                    record.update(retry_refused=True, retry_refused_reason="STAGE_RETRY_SPENT")
                    retry = False
                if self._checkpoint:
                    await self._checkpoint.write(key, record)
                if not retry:
                    raise
                # THE PROVIDER'S STATED PAUSE IS A FLOOR, AND THE WAIT IS
                # JITTERED (LM-18, OM-22, H1-N8). A fixed 1/2/4 s schedule
                # ignored a 503's Retry-After and sent every concurrent
                # generation's retry at the same instant. The pause is what the
                # provider asked for, never less than the bounded step, spread
                # upward like the leaf's own rate-limit wait; a pause the
                # generation deadline cannot fund is not waited out to buy a
                # call that would be refused anyway.
                pause = _jittered(max(min(2.0**index, 4.0), retry_after_seconds(exc) or 0.0))
                remaining = generation_seconds_remaining(req.generation_deadline_monotonic)
                if remaining is not None and pause + float(MIN_PROVIDER_CALL_SECONDS) > remaining:
                    raise
                await self._sleep(pause)
                continue
            # The answer satisfied this exact schema (checked above); the result
            # travels with it so the pipeline does not check it again (HX F-G14).
            from app.features.plan_generation.policy.failure_policy import schema_digest

            response = replace(
                response,
                technical_recovery_attempts=index,
                contract_checked=schema_digest(req.tool_schema),
            )
            if self._checkpoint:
                complete = await self._checkpoint.completed(record, response)
                await self._checkpoint.write(key, complete)
            return response
        raise CandidateRecoveryError(
            "The persisted technical recovery budget is exhausted."
        ) from last
