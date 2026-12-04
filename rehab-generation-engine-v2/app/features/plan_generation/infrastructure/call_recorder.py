"""Write-ahead recording of every model call (G0) - the persistence half.

The task context, prompt identity and exception classification live in
`application.call_ledger` (pure). This module owns the database writes and
therefore lives in the infrastructure layer.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from app.core.db_retry import retry_db_outage
from app.core.db_thread import db_in_thread
from app.features.plan_generation.application import spend_ledger
from app.features.plan_generation.application.ports import LLMResponse
from app.features.plan_generation.application.generation_strategy import SINGLE_REQUEST_STAGE
from app.features.plan_generation.domain.errors import ContextOverflowError, LLMTimeoutError
from app.features.plan_generation.application.call_ledger import (
    _CONTEXT,
    NEVER_SENT_OUTCOMES,
    UnledgeredDispatchError,
    _classify_exception,
    _usage_from,
    is_evaluation,
    prompt_sha,
    request_artifact,
)

from app.features.plan_generation.infrastructure.provider_observation import (
    sanitize_observation,
    stream_open_listener,
)

logger = logging.getLogger(__name__)


# job_id -> physical provider requests this PROCESS has on the wire for it.
#
# A lease lost mid-call used to cancel the call (forensic R6-02): the run's own
# heartbeat cancelled its task, the vendor request was aborted, and the new
# owner of the job found a `pending` reservation with no answer, which it may
# never buy again (PendingDispatchUnresolved). The answer was already paid for
# and would have been replayable: `_finalise` admits the exact reservation
# holder even after a re-claim, and the new owner's checkpoint reconciles a
# completed receipt without dispatching. The heartbeat reads this count and
# lets an in-flight request finish; the next reservation is refused by the
# claim fence, so no NEW paid request follows a lost lease.
_IN_FLIGHT: dict[str, int] = {}


def calls_in_flight(job_id: str) -> int:
    """Physical provider requests this process is awaiting for `job_id`."""
    return _IN_FLIGHT.get(job_id, 0)


class ClaimNotCurrentError(BaseException):
    """This claim no longer holds the job as running, so the call was not dispatched.

    Raised by the write-ahead insert: a provider call with no ledger row is
    spend that nothing can reconcile (A-DUR-10). The job was re-claimed,
    requeued or cancelled, so the run must stop, and that is not a failure.

    A BaseException, like SystemExit, so that the `except Exception` wrappers
    between here and the worker let it through unchanged. Several of them log
    at ERROR and wrap (use_case's port boundary, the candidate pipeline, the
    fallback leg). The worker catches it by name and stops quietly.
    """

    # Every raise site is before the wire (reservation, replay, wire-budget
    # reservation, checkpoint fence): the ledger records it as never sent.
    dispatched = False


STAGE_PURPOSE = {
    "translate_plan_presentations": "Presentation translation: render English master text in the requested languages while preserving structured values and stored registry content",
    "verify_plan_presentations": "Presentation verification: independently check translated clinical text against the unchanged English master",
    "assess_patient_context": "Call 1: interpret this patient (problems, deficits, goals, risks, knowledge gaps)",
    "author_grounded_rehabilitation_plan": "Call 2: author the individualized plan over selected registry exercises and gap evidence",
    SINGLE_REQUEST_STAGE: "Experimental generation: interpret the supplied case and author the complete plan in one request; independent verification follows separately",
    "verify_complete_artifact": "Call 3: verify the complete plan against the patient",
    "repair_rejected_artifact_paths": "Call 3 bounded repair of verifier-rejected paths",
    "recheck_repaired_artifact_paths": "Call 3 independent recheck of repaired paths",
}
_REASON_MAX = 300

# The explicit logical-call id of the three-call contract (LM-21, OM-46): the
# verifier's batches, its bounded repair and its recheck are all logical call 3.
LOGICAL_CALL = {
    "translate_plan_presentations": 3,
    "verify_plan_presentations": 3,
    "assess_patient_context": 1,
    "author_grounded_rehabilitation_plan": 2,
    SINGLE_REQUEST_STAGE: 2,
    "verify_complete_artifact": 3,
    "repair_rejected_artifact_paths": 3,
    "recheck_repaired_artifact_paths": 3,
}


def _service_tiers(observation: dict[str, Any] | None) -> dict[str, str | None]:
    """The tier asked for and the tier served, as plain ledger columns (OM-44)."""
    observation = observation or {}
    state = observation.get("requested_service_tier_state")
    requested = (
        observation.get("requested_service_tier")
        if state == "explicit"
        else "default"
        if state == "omitted"
        else None
    )
    return {
        "requested_service_tier": requested,
        "served_service_tier": observation.get("returned_service_tier"),
    }


def call_reason(stage: str, request: Any, previous_failure: str | None) -> str:
    """The demonstrable, PHI-free reason for one physical provider request."""
    reason = STAGE_PURPOSE.get(stage, f"stage {stage}")
    detail = str(getattr(request, "call_reason", None) or "").strip()
    if detail:
        reason += f" - {detail}"
    if previous_failure is not None:
        reason = f"technical retry after {previous_failure or 'a failed attempt'}: " + reason
    return reason if len(reason) <= _REASON_MAX else reason[: _REASON_MAX - 1] + "…"


def _reaches_a_vendor(provider: Any) -> bool:
    """False only when the adapter under this leaf is the local fixture provider.

    That provider never opens a socket and bills 0.0 (`LLM_FIXTURE_MODE`, which
    `Settings` refuses outside development and test). Every other adapter,
    including one this cannot identify, is treated as paid: the exemption is
    closed by default. Walks the wrappers between the leaf and the adapter
    (spend tracking), bounded so a cyclic chain cannot spin.
    """
    from app.features.plan_generation.infrastructure.fixture_provider import FixtureLLMProvider

    for _ in range(8):
        if isinstance(provider, FixtureLLMProvider):
            return False
        provider = getattr(provider, "_inner", None)
        if provider is None:
            return True
    return True


def _serialise_evaluation_reservations(db: Any, ledger_key: str) -> None:
    """Hold an evaluation run's reservations in one order until this commit.

    A job's count and insert are serialised by the exclusive lock on its job
    row (`claim_is_current`). A run has no job row, so its key takes that
    role: two concurrent requests, in one process or two, cannot both take
    the run's last slot. SQLite takes its single writer reservation before
    the count instead (admission.lock_admission does the same).
    """
    from sqlalchemy import text

    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:ledger_key))"),
            {"ledger_key": ledger_key},
        )
    elif dialect == "sqlite":
        _take_sqlite_writer_reservation(db)


def _take_sqlite_writer_reservation(db: Any) -> None:
    """SQLite has no row locks (FOR UPDATE is dropped): take its single writer
    reservation so a count and the insert that depends on it are one critical section.
    A no-op on every other dialect, whose row or advisory lock does this."""
    from sqlalchemy import text

    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("UPDATE plan_generation_calls SET id = id WHERE 0"))


def _possibly_sent(row: Any, attempt_no: int | None) -> bool:
    """call_ledger.possibly_sent: the one answer every counter reads."""
    from app.features.plan_generation.application.call_ledger import possibly_sent

    return possibly_sent(row, attempt_no)


def _assert_three_call_contract(db: Any, job_id: str, stage: str, attempt_no: int | None = None) -> None:
    """EXACTLY THREE PAID CALLS (owner, 2026-10-09), enforced where a request becomes one.

    A generation reserves only ASSESS, AUTHOR and VERIFY, each once in the job's
    whole life: any row of the stage that may have reached the provider - a
    completed, failed, cancelled or still pending one - is its one call, so a
    retry, a second batch and a re-dispatch after a wait are refused here,
    under the job lock, before anything is sent. A refresh never comes here.
    """
    from app.features.plan_generation.application.dispatch_budget import (
        LogicalCallContractRefused,
        PhysicalCallCapReached,
    )
    from app.features.plan_generation.application.generation_strategy import stages_for
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_job import PlanGenerationJob

    # The JOB'S strategy names its stages (generation_strategy.py): the
    # production contract's three, or the experiment's one request plus the
    # shared independent verification. A row written before the column is the
    # production contract.
    strategy = db.query(PlanGenerationJob.generation_strategy).filter(PlanGenerationJob.id == job_id).scalar()
    allowed = stages_for(strategy)
    if stage not in allowed:
        raise LogicalCallContractRefused(
            f"{stage} is not one of this generation's {len(allowed)} calls ({strategy or 'three_stage'}); "
            "no request was dispatched.")
    rows = (
        db.query(PlanGenerationCall)
        .filter(
            PlanGenerationCall.job_id == job_id,
            PlanGenerationCall.stage == stage,
            PlanGenerationCall.refresh_id.is_(None),
            PlanGenerationCall.outcome.notin_(NEVER_SENT_OUTCOMES),
        )
        .all()
    )
    if any(_possibly_sent(row, attempt_no) for row in rows):
        raise PhysicalCallCapReached(
            f"{stage} has made its one call in this generation; it is never repeated. "
            "No request was dispatched.")


def _assert_logical_call_contract(db: Any, job_id: str, stage: str) -> None:
    """Refuse a reservation the logical-call contract does not admit (X-SM).

    Runs inside the reservation transaction, under the job row's exclusive
    lock, so the answer cannot change before the row is inserted.
    """
    from app.features.plan_generation.application.dispatch_budget import (
        LOGICAL_CALL_PREREQUISITE,
        LogicalCallContractRefused,
    )
    from app.models.plan_generation_call import PlanGenerationCall

    needed = LOGICAL_CALL_PREREQUISITE.get(stage)
    if needed is None:
        return
    for prerequisite in (needed if isinstance(needed, tuple) else (needed,)):
        done = (
            db.query(PlanGenerationCall.id)
            .filter(
                PlanGenerationCall.job_id == job_id,
                PlanGenerationCall.stage == prerequisite,
                PlanGenerationCall.refresh_id.is_(None),
                PlanGenerationCall.outcome == "completed",
            )
            .first()
        )
        if done is None:
            raise LogicalCallContractRefused(
                f"{stage} requires a completed {prerequisite} in this job; no request was dispatched."
            )


# A request the vendor rejected before generating (HTTP 400/422; staging 2026-10-17:
# two verify calls, 400 "Schema is too complex.") is unbilled: it refunds its
# engineering reservation like a never-sent one.
_REQUEST_REJECTED_CLASSES = frozenset({"BadRequestError", "UnprocessableEntityError"})


class RecordingLLMProvider:
    """Leaf boundary inside retry/fallback: each provider attempt gets a row.

    No ledger, no dispatch: a request with no call-ledger context open is
    refused here, before the network (audit A7). Open one with
    `call_ledger.begin` (a claimed job) or `call_ledger.begin_evaluation`
    (an evaluation run). Only the local fixture provider runs without one.
    """

    def __init__(
        self, inner: Any, *, record_artifacts: bool = True, provider_name: str = ""
    ) -> None:
        self._inner = inner
        self._record_artifacts = record_artifacts
        self._provider_name = provider_name

    async def call_with_tool(self, request: Any) -> Any:
        from app.features.plan_generation.application.dispatch_budget import assert_dispatch_budget

        ctx = _CONTEXT.get()
        stage = str(getattr(request, "generation_stage", None) or spend_ledger.UNATTRIBUTED_STAGE)
        if ctx is None and _reaches_a_vendor(self._inner):
            # NO LEDGER, NO DISPATCH (audit A7). Without a context this call
            # would leave no row, meet no cap and stay invisible to the cost
            # alert: host evaluation scripts spent $65.45 that way on
            # 2026-10-01. Refused before anything is reserved or sent, on every
            # retry and fallback leg, since each leg is wrapped by this leaf.
            raise UnledgeredDispatchError(
                f"{stage}: no call ledger is open, so this provider request would leave "
                "no durable record and meet no cap. Open one with call_ledger.begin "
                "(a claimed job) or call_ledger.begin_evaluation (an evaluation run). "
                "No request was dispatched."
            )
        assert_dispatch_budget(request)  # Every retry/fallback leg, before a physical ledger row.
        sha = prompt_sha(request)
        row_id = None
        reservation_token = uuid.uuid4().hex
        if ctx is not None:
            call_index = ctx["next_index"]
            ctx["next_index"] = call_index + 1
            row_id = await self._insert_pending(ctx, call_index, stage, sha, request, reservation_token=reservation_token)
        t0 = time.monotonic()
        response = None
        exc: BaseException | None = None
        physical_token = spend_ledger._PHYSICAL_CALL_ID.set(row_id)
        # THE PROVIDER'S REQUEST ID REACHES THE ROW WHEN THE STREAM OPENS
        # (register RC-2). It was written only by _finalise, so a process
        # killed mid-stream left a possibly billed call with no id to
        # reconcile against the vendor's records.
        opened: list[asyncio.Task] = []
        listener_token = None
        if row_id is not None:
            loop = asyncio.get_running_loop()

            def _on_stream_open(request_id: str | None, state: str) -> None:
                opened.append(
                    loop.create_task(
                        self._record_stream_open(row_id, reservation_token, request_id, state)
                    )
                )

            listener_token = stream_open_listener.set(_on_stream_open)
        flight_key = str(ctx["job_id"]) if row_id is not None and ctx is not None else None
        if flight_key is not None:
            _IN_FLIGHT[flight_key] = _IN_FLIGHT.get(flight_key, 0) + 1
        try:
            response = await self._inner.call_with_tool(request)
            if row_id is not None and isinstance(response, LLMResponse):
                response = replace(response, physical_call_id=row_id)
            return response
        except (asyncio.TimeoutError, TimeoutError) as e:
            # TYPE THE TIMEOUT WHERE THE STAGE IS KNOWN, FOR EVERY STAGE.
            #
            # G1 typed the timeout of ONE stage: `use_case` converted a bare
            # TimeoutError to LLMTimeoutError only around plan authoring
            # (use_case.py). A timeout in interpretation, grounding,
            # verification or evidence translation therefore still surfaced as
            # LLMUpstreamError -> durable code LLM_UPSTREAM_ERROR, which the
            # doctor's UI classifies TRANSIENT and answers with "try again" —
            # the exact remedy G1 proved wrong, because the same call cannot
            # succeed by being re-run at the same size (audit H1 gap G2-a).
            # This wrapper surrounds each provider leaf and is the place that
            # knows the stage for every call, so the conversion happens here.
            exc = LLMTimeoutError(
                str(e) or "provider call exceeded its per-call deadline",
                stage=stage,
                elapsed_s=round(time.monotonic() - t0, 1),
            )
            # Preserve provider-reported usage if a typed deadline is layered
            # over an exception that already carries it.
            if getattr(e, "usage", None) is not None:
                exc.usage = e.usage
            for attribute in (
                "deadline_ceiling_reached",
                "effective_deadline_s",
                "provider_observation",
            ):
                if hasattr(e, attribute):
                    setattr(exc, attribute, getattr(e, attribute))
            raise exc from e
        except BaseException as e:  # noqa: BLE001 - finalised below, always re-raised
            exc = e
            raise
        finally:
            if flight_key is not None:
                remaining = _IN_FLIGHT.get(flight_key, 1) - 1
                if remaining > 0:
                    _IN_FLIGHT[flight_key] = remaining
                else:
                    _IN_FLIGHT.pop(flight_key, None)
            if listener_token is not None:
                stream_open_listener.reset(listener_token)
            if opened:
                # The open record lands before the final one, never after it.
                await asyncio.gather(*opened, return_exceptions=True)
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            observation = sanitize_observation(
                getattr(exc if exc is not None else response, "provider_observation", None)
            )
            if exc is None:
                usage = _usage_from(response)
                # Some adapters report an output cap on the response instead
                # of raising. Keep its billed usage and partial artifact, but
                # never let crash recovery reconcile it as completed work.
                outcome = "truncated" if getattr(response, "truncated", False) else "completed"
                error_class = None
            else:
                usage = _usage_from(exc)
                outcome = _classify_exception(exc)
                error_class = type(exc).__name__
                artifact = getattr(exc, "response_artifact", None)
                if isinstance(artifact, dict):
                    # Keep failed local postprocessing inspectable without
                    # treating this response as completed/replayable work.
                    response = SimpleNamespace(tool_input=artifact)
                physical_call = not isinstance(exc, ContextOverflowError) and getattr(exc, "physical_call", True) is not False
                if not physical_call:
                    # ContextOverflow.input_tokens is a local measurement,
                    # never billed usage. No vendor request was dispatched.
                    usage = {"input_tokens": 0, "output_tokens": 0, "estimated_cost_usd": 0.0}
                    if row_id is not None and ctx is not None and outcome in NEVER_SENT_OUTCOMES:
                        # Its reserved slot goes back to the job (C4-3).
                        ctx["never_sent"] = int(ctx.get("never_sent") or 0) + 1
                        counts = ctx.get("presentation_counts") or {}
                        if stage in counts:
                            counts[stage] = max(0, counts[stage] - 1)
                if self._provider_name:
                    usage.setdefault("provider", self._provider_name)
                usage.setdefault("latency_ms", elapsed_ms)
                usage_basis = None
                # Billed work of unknown size: a timeout after the wire
                # reservation (OM-3, R1-04), or a stream the provider opened
                # (it accepted the request and generated) that then broke or
                # was cancelled (B-17: aborted streams). A refusal or a
                # cancellation before any stream keeps unknown usage.
                possibly_billed = outcome == "timeout" or (
                    (observation or {}).get("stream_end") is not None
                )
                if physical_call and possibly_billed and row_id is not None and any(
                    usage.get(key) is None for key in ("input_tokens", "output_tokens", "estimated_cost_usd")
                ):
                    # Billed work of unknown size after its wire reservation:
                    # its spend is the reserved estimate, never NULL, and
                    # labelled so.
                    reserved = await self._reserved_estimate(row_id)
                    if reserved:
                        for key, value in reserved.items():
                            if usage.get(key) is None:
                                usage[key] = value
                        usage_basis = "reserved_estimate"
                        observation = {**(observation or {}), "usage_basis": usage_basis}
                spend_ledger.record_aborted(
                    stage=stage,
                    outcome=outcome,
                    input_tokens=usage.get("input_tokens"),
                    output_tokens=usage.get("output_tokens"),
                    cache_read_tokens=usage.get("cached_tokens"),
                    reasoning_tokens=usage.get("reasoning_tokens"),
                    estimated_cost_usd=usage.get("estimated_cost_usd"),
                    latency_ms=int(usage.get("latency_ms") or elapsed_ms),
                    model=str(usage.get("model") or ""),
                    physical_call=physical_call,
                    usage_basis=usage_basis,
                )
            if not (observation or {}).get("usage_basis") and all(
                usage.get(key) is not None for key in ("input_tokens", "output_tokens", "estimated_cost_usd")
            ) and outcome not in NEVER_SENT_OUTCOMES:
                observation = {**(observation or {}), "usage_basis": "provider_reported"}
            if self._provider_name:
                usage.setdefault("provider", self._provider_name)
            try:
                await self._finalise(
                    row_id, outcome, usage, error_class, elapsed_ms, response, observation,
                    reservation_token=reservation_token,
                )
            finally:
                # Campaign settlement is separate from clinic eligibility.
                # A failure here retains the conservative reservation.
                if ctx is not None and row_id is not None:
                    try:
                        from . import engineering_spend_budget as engineering
                        if engineering.configured():
                            identity = f"llm:{ctx['job_id']}:{row_id}"
                            reported = (observation or {}).get("usage_basis") == "provider_reported"
                            rejected = outcome == "provider_error" and error_class in _REQUEST_REJECTED_CLASSES
                            def settle_engineering():
                                engineering.settle(engineering.existing(identity),
                                    usage.get("estimated_cost_usd") if reported else None,
                                    never_sent=outcome in NEVER_SENT_OUTCOMES or rejected)
                            await db_in_thread(settle_engineering)
                    except Exception:
                        logger.exception("engineering_llm_settlement_failed")
                spend_ledger._PHYSICAL_CALL_ID.reset(physical_token)

    async def preflight(self) -> dict:
        preflight = getattr(self._inner, "preflight", None)
        if not callable(preflight):
            raise AttributeError(f"{type(self._inner).__name__} exposes no preflight()")
        return await preflight()

    def get_status_map(self) -> dict:
        status = getattr(self._inner, "get_status_map", None)
        return status() if callable(status) else {}

    async def _reserved_estimate(self, row_id: int) -> dict[str, Any] | None:
        """The row's wire reservation as usage (input/output tokens, cost), or None."""

        def _read() -> dict[str, Any] | None:
            from app.db.database import SessionLocal
            from app.features.plan_generation.infrastructure.wire_spend_budget import reserved_usage
            from app.models.plan_generation_call import PlanGenerationCall

            with SessionLocal() as db:
                row = db.query(PlanGenerationCall).filter(PlanGenerationCall.id == row_id).one_or_none()
                reserved = reserved_usage(row.provider_observation_json if row is not None else None)
            if reserved is None:
                return None
            return {key: reserved[key] for key in ("input_tokens", "output_tokens", "estimated_cost_usd")}

        try:
            return await db_in_thread(_read)
        except Exception:  # noqa: BLE001 - the row keeps NULL usage, counted as unknown
            logger.warning("reserved_estimate_unreadable call=%s", row_id)
            return None

    async def _record_stream_open(
        self, row_id: int, reservation_token: str, request_id: str | None, state: str
    ) -> None:
        """Merge the provider's request id into the still-pending reserved row.

        Best-effort and fenced on the reservation: a row already finalised is
        left as its finalisation wrote it.
        """

        def _write() -> None:
            from app.db.database import SessionLocal
            from app.models.plan_generation_call import PlanGenerationCall

            db = SessionLocal()
            try:
                row = (
                    db.query(PlanGenerationCall)
                    .filter(
                        PlanGenerationCall.id == row_id,
                        PlanGenerationCall.reservation_token == reservation_token,
                        PlanGenerationCall.outcome == "pending",
                    )
                    .with_for_update()
                    .one_or_none()
                )
                if row is None:
                    return
                row.provider_observation_json = {
                    **(row.provider_observation_json or {}),
                    "provider_request_id": request_id,
                    "provider_request_id_state": state,
                    "stream_opened": True,
                }
                db.commit()
            finally:
                db.close()

        try:
            await retry_db_outage(lambda: db_in_thread(_write), label="plan_call_stream_open")
        except Exception:  # noqa: BLE001 - the finalisation still records the id
            logger.exception("plan_call_stream_open_record_failed row_id=%s", row_id)

    # ---- persistence: the insert fails closed, the finalise is best-effort ----
    async def _insert_pending(
        self, ctx: dict[str, Any], call_index: int, stage: str, sha: str, request: Any,
        *, reservation_token: str | None = None,
    ) -> int:
        reservation_token = reservation_token or uuid.uuid4().hex
        artifact = request_artifact(request) if self._record_artifacts else None
        if ctx.get("refresh_id"):
            from .presentation_refresh import reserve_refresh_call
            return await reserve_refresh_call(ctx, call_index, stage, sha, request,
                reservation_token=reservation_token, artifact=artifact)
        from .provider_selection import selection_of, substitution_reason

        vendor_substitution = substitution_reason(selection_of(self._inner))


        def _write() -> int:
            from app.db.database import SessionLocal
            from app.features.plan_generation.infrastructure.job_repo import claim_is_current
            from app.models.plan_generation_call import PlanGenerationCall
            from app.features.plan_generation.application.dispatch_budget import (
                MAX_PRESENTATION_CALLS,
                PRESENTATION_STAGE_CAPS,
                PRESENTATION_STAGES,
                PhysicalCallCapReached,
                physical_call_cap,
            )

            db = SessionLocal()
            try:
                # Serialize reservation across every task/process claiming this job.
                # Hold this exclusive lock through count + insert + commit. A shared
                # lock or an in-memory count permits two simultaneous fourth calls.
                if is_evaluation(ctx):
                    # An evaluation run has no job to fence, and needs no fake
                    # job row: its key serialises the reservation instead.
                    _serialise_evaluation_reservations(db, ctx["job_id"])
                else:
                    # The job row's exclusive lock serialises on Postgres; SQLite drops
                    # FOR UPDATE, so its writer reservation is taken before the count
                    # (measured 2026-10-11: two concurrent verify reservations both
                    # admitted without it).
                    _take_sqlite_writer_reservation(db)
                    if not claim_is_current(db, job_id=ctx["job_id"], exclusive=True):
                        # A displaced claim records nothing, and so dispatches nothing (A-DUR-10).
                        raise ClaimNotCurrentError(
                            f"job {ctx['job_id']} is no longer running under attempt "
                            f"{ctx['attempt_no']}; the model call was not dispatched"
                        )
                if not is_evaluation(ctx):
                    _assert_logical_call_contract(db, ctx["job_id"], stage)
                existing = db.query(PlanGenerationCall).filter_by(reservation_token=reservation_token).one_or_none()
                if existing is None:
                    # A reservation already written (its acknowledgement lost) is
                    # reused below; any NEW reservation meets the contract first.
                    _assert_three_call_contract(db, ctx["job_id"], stage, ctx.get("attempt_no"))
                if existing is not None:
                    identity = (existing.job_id, existing.attempt_no, existing.call_index, existing.stage, existing.prompt_sha)
                    if identity != (ctx["job_id"], ctx["attempt_no"], call_index, stage, sha) or existing.outcome != "pending":
                        raise ClaimNotCurrentError("Reservation identity cannot be reused for different or completed work")
                    # The first COMMIT may have succeeded without its caller
                    # receiving acknowledgement. Reuse it before the cap count.
                    return int(existing.id)
                # Every reservation of this job, including previous worker claims.
                # A service wait cannot create new clinical or presentation quota.
                # A row refused before the wire is no request (C4-3), nor is an
                # earlier attempt's pending row that never got its wire
                # reservation (_possibly_sent); every other pending row counts.
                job_rows = (
                    db.query(PlanGenerationCall)
                    .filter(
                        PlanGenerationCall.job_id == ctx["job_id"],
                        PlanGenerationCall.refresh_id.is_(None),
                        PlanGenerationCall.outcome.notin_(NEVER_SENT_OUTCOMES),
                    )
                    .all()
                )
                sent_rows = [row for row in job_rows if _possibly_sent(row, ctx.get("attempt_no"))]
                made = len(sent_rows)
                cap = physical_call_cap(ctx.get("physical_call_cap"))
                presentation_rows = [row for row in sent_rows if row.stage in PRESENTATION_STAGES]                     if not is_evaluation(ctx) else []
                presentation_count = len(presentation_rows)
                clinical_count = made - presentation_count
                if made >= cap + (0 if is_evaluation(ctx) else MAX_PRESENTATION_CALLS):
                    raise PhysicalCallCapReached("The derived overall request ceiling is exhausted; no request was dispatched.")
                if stage in PRESENTATION_STAGES and not is_evaluation(ctx):
                    if (sum(row.stage == stage for row in presentation_rows) >= PRESENTATION_STAGE_CAPS[stage]
                            or presentation_count >= MAX_PRESENTATION_CALLS):
                        raise PhysicalCallCapReached("The dedicated presentation operations are fully reserved; no further request was dispatched.")
                elif clinical_count >= cap:
                    raise PhysicalCallCapReached(
                        f"The generation has reserved {clinical_count} clinical provider requests; "
                        f"the clinical limit is {cap}. No further request was dispatched."
                    )
                # A TECHNICAL RETRY RE-SENDS THE SAME REQUEST (S2). Matching on
                # the stage alone labelled every concurrent sibling -- a
                # presentation chunk or a size-split Call 3 batch still in
                # flight, i.e. `pending` -- as a "technical retry after
                # pending": 240 of 376 preview rows, 0 of them a re-send
                # (2026-10-08 LIVE measurement). Only an earlier row carrying
                # the identical request (`prompt_sha`) makes this one its retry.
                earlier = (
                    db.query(PlanGenerationCall.outcome, PlanGenerationCall.error_class)
                    .filter(
                        PlanGenerationCall.job_id == ctx["job_id"],
                        PlanGenerationCall.stage == stage,
                        PlanGenerationCall.prompt_sha == sha,
                    )
                    .order_by(PlanGenerationCall.call_index.desc())
                    .first()
                )
                failed_before = (
                    (earlier.error_class or earlier.outcome or "")
                    if earlier is not None and earlier.outcome != "completed"
                    else None
                )
                row = PlanGenerationCall(
                    reservation_token=reservation_token,
                    job_id=ctx["job_id"],
                    attempt_no=ctx["attempt_no"],
                    stage=stage,
                    call_reason=call_reason(stage, request, failed_before),
                    logical_call=LOGICAL_CALL.get(stage),
                    # A technical re-send names the earlier failure; otherwise a
                    # request served by a vendor other than the configured one
                    # names that substitution (provider_selection.py), so the
                    # ledger never shows a vendor the owner did not choose as
                    # if it were the choice.
                    fallback_reason=(failed_before[:80] if failed_before else vendor_substitution),
                    call_index=call_index,
                    routing_tier=getattr(request, "routing_tier", None),
                    reasoning_effort=getattr(request, "thinking_effort", None),
                    deadline_s=(
                        int(getattr(request, "deadline_s"))
                        if getattr(request, "deadline_s", None) is not None
                        else None
                    ),
                    max_output_tokens=getattr(request, "max_output_tokens", None),
                    outcome="pending",
                    prompt_sha=sha,
                    request_json=artifact,
                )
                db.add(row)
                db.commit()
                ctx["presentation_counts"] = {name: sum(r.stage == name for r in presentation_rows)
                                               + int(stage == name) for name in PRESENTATION_STAGES} if not is_evaluation(ctx) else {}
                ctx["presentation_completed"] = [r.stage for r in presentation_rows if r.outcome == "completed"]
                return int(row.id)
            finally:
                db.close()

        # No row, no dispatch (review M1): the C2 cap counts these rows, and a
        # call without one is spend nothing can reconcile. An outage is waited
        # out; after that, or on any other error, the call is not made.
        return await retry_db_outage(lambda: db_in_thread(_write), label="plan_call_ledger_insert")

    async def _finalise(
        self,
        row_id: int | None,
        outcome: str,
        usage: dict[str, Any],
        error_class: str | None,
        elapsed_ms: int,
        response: Any,
        observation: dict[str, Any] | None = None,
        *, reservation_token: str | None = None,
    ) -> None:
        if row_id is None:
            return
        tool_input = getattr(response, "tool_input", None) if response is not None else None

        def _write() -> None:
            from app.db.database import SessionLocal
            from app.features.plan_generation.infrastructure.job_repo import claim_is_current
            from app.models.plan_generation_call import PlanGenerationCall

            db = SessionLocal()
            try:
                ctx = _CONTEXT.get() or {}
                if not ctx.get("job_id") or not ctx.get("attempt_no"):
                    return
                receipt = db.query(PlanGenerationCall).filter(
                    PlanGenerationCall.id == row_id,
                    PlanGenerationCall.outcome == "pending",
                    PlanGenerationCall.job_id == ctx["job_id"],
                    PlanGenerationCall.attempt_no == ctx["attempt_no"],
                )
                if reservation_token is not None:
                    # A lease fences clinical decisions, not facts about an
                    # already reserved physical request. Only its exact holder
                    # may finalize this immutable receipt, even after reclaim.
                    receipt = receipt.filter(
                        PlanGenerationCall.reservation_token == reservation_token,
                        PlanGenerationCall.job_id == ctx["job_id"],
                        PlanGenerationCall.attempt_no == ctx["attempt_no"],
                    )
                elif ctx.get("job_id") and not claim_is_current(
                    db, job_id=ctx["job_id"], statuses=None
                ):
                    # Historical/direct callers have no reservation capability.
                    return
                # THE COLUMN RECORDS THE CAP THAT WENT ON THE WIRE. The insert
                # wrote the request's visible need (req.max_output_tokens);
                # the adapter then sized a reasoning-inclusive ceiling from it
                # and sent that. An LLM_TRUNCATED row therefore showed a cap
                # the provider never applied (staging: 12,845 recorded, 18,350
                # sent). The wire cap is known only once the adapter reports
                # it; the need stays in request_json.
                wire_cap = (observation or {}).get("wire_max_output_tokens")
                prior_observation = receipt.one().provider_observation_json or {}
                from app.features.plan_generation.infrastructure.wire_spend_budget import (
                    reserved_usage,
                )

                # The model that went on the wire is a fact about the request,
                # known from its reservation even when the provider reported no
                # usage (LM-21: failed rows read model "unknown").
                wire_model = (reserved_usage(prior_observation) or {}).get("model")
                model = usage.get("model") or wire_model
                retained_observation = observation
                if prior_observation.get("budget_reservation"):
                    retained_observation = {
                        **(observation or {}),
                        "budget_reservation": prior_observation["budget_reservation"],
                    }
                if prior_observation.get("provider_request_id") and not (
                    retained_observation or {}
                ).get("provider_request_id"):
                    # A cancelled or raised call carries no observation of its
                    # own; the id recorded at stream open is kept (RC-2).
                    retained_observation = {
                        **(retained_observation or {}),
                        "provider_request_id": prior_observation["provider_request_id"],
                        "provider_request_id_state": prior_observation.get(
                            "provider_request_id_state", "reported"
                        ),
                    }
                receipt.update(
                    {
                        **({"max_output_tokens": int(wire_cap)} if wire_cap else {}),
                        "outcome": outcome,
                        "ended_at": datetime.now(timezone.utc),
                        "input_tokens": usage.get("input_tokens"),
                        "cached_tokens": usage.get("cached_tokens"),
                        "output_tokens": usage.get("output_tokens"),
                        "reasoning_tokens": usage.get("reasoning_tokens"),
                        "latency_ms": usage.get("latency_ms", elapsed_ms),
                        "estimated_cost_usd": usage.get("estimated_cost_usd"),
                        "model": (str(model)[:80] if model else None),
                        **_service_tiers(observation),
                        "provider": (
                            str(usage.get("provider"))[:20] if usage.get("provider") else None
                        ),
                        "error_class": error_class,
                        "provider_observation_json": retained_observation,
                        "response_json": (
                            tool_input
                            if (self._record_artifacts and tool_input is not None)
                            else None
                        ),
                    },
                    synchronize_session=False,
                )
                db.commit()
            finally:
                db.close()

        # THE PAID ANSWER IS RECORDED THROUGH AN OUTAGE, LIKE ITS RESERVATION.
        # Finalising is one idempotent UPDATE of this row, so it is re-run while
        # the database is unreachable (`retry_db_outage`, ~1 min). A single
        # attempt left a connection reset after the vendor answered as a paid
        # call stuck `pending` with no usage, which later read as an unresolved
        # dispatch and refused the patient's Retry and every new Generate
        # (audit C probe C4, engine 59eb4abf). A refusal that is not an outage
        # is still logged and not raised: the answer is already in hand.
        try:
            await retry_db_outage(lambda: db_in_thread(_write), label="plan_call_ledger_finalise")
        except Exception:  # noqa: BLE001
            logger.exception(
                "plan_call_ledger_finalise_failed row_id=%s outcome=%s", row_id, outcome
            )
        ctx = _CONTEXT.get()
        if is_evaluation(ctx):
            await self._replay_evaluation_usage(str(ctx["job_id"]))

    async def _replay_evaluation_usage(self, ledger_key: str) -> None:
        """Give usage accounting this run's settled calls, as the worker does for a job.

        A job's canonical `llm_usage_logs` rows are written by the worker when
        the job ends. An evaluation run has no worker, so each settled call
        replays the run's settled calls (idempotent, keyed by physical call
        id; an earlier missed write is repaired by the next). Telemetry: a
        failure is logged, never raised. The cost alert itself reads this
        physical ledger, so it never depends on the copy.
        """

        def _write() -> None:
            from app.db.database import SessionLocal
            from app.features.plan_generation.infrastructure.usage_reconciliation import (
                reconcile_canonical_evaluation_usage,
            )

            db = SessionLocal()
            try:
                reconcile_canonical_evaluation_usage(db, ledger_key=ledger_key)
            finally:
                db.close()

        try:
            await db_in_thread(_write)
        except Exception:  # noqa: BLE001
            logger.exception("evaluation_usage_replay_failed ledger_key=%s", ledger_key)
