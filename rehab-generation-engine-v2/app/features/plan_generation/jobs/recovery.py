"""Restart durability for plan-generation jobs.

The queue is durable (a `plan_generation_jobs` row) but execution is not: the
in-process worker holds a job's liveness only in an `asyncio` task. A deploy
mid-generation therefore destroyed 5-10 minutes of paid Opus work, and the
previous design converted that loss into a terminal `failed`/PROCESS_RESTART
that a human had to notice and resubmit by hand.

This module makes an interrupted job RESUME instead:

  * ``release_jobs_for_shutdown`` — called during graceful shutdown, BEFORE the
    DB engine is disposed. Hands this worker's in-flight jobs back to the queue
    (``queued``, owner cleared) so the incoming container picks them up
    immediately, with no heartbeat-timeout wait and no attempt consumed.

  * ``recover_orphaned_jobs`` — called on a clock by the dispatcher's
    stuck-job watchdog (``worker._sweep_stuck_jobs``), its only caller: the
    host no longer runs a startup sweep (the first periodic pass runs one
    interval after the dispatcher starts, and adopts orphans only once the
    process has seen the database reachable for a staleness window).
    Re-queues and re-schedules every genuinely orphaned job, bounded by
    ``MAX_ATTEMPTS``. A startup-only sweep, as it once was, ran only when the
    PROCESS died, so a job whose worker task died inside a surviving process
    stayed `running` with nothing running it until the next deploy.

  * ``recover_stuck_approvals`` — the same repair for the OTHER interruptible
    hand-off. Approval is three commits (claim `approving`, write the plan, mark
    approved) and a death between the last two parks the job in `approving`
    forever, with a committed plan no job points at. It resolves forward onto
    the plan that exists or backward to `succeeded`, and never re-generates.

**Orphaned is proven, not assumed.** The old rationale was "on a single instance
any pre-terminal row at startup necessarily belongs to a dead process". That is
false on App Service, which recycles containers *overlapped*: the incoming
instance runs its startup sweep while the outgoing one is still generating, so
the sweep would fail a job that is very much alive. A row is treated as orphaned
only when it is unowned (``worker_id IS NULL`` — cleanly released, or predating
this feature) or its heartbeat has gone stale past ``HEARTBEAT_STALE_SECONDS``.
A job beating right now in another live process is left strictly alone.

**The invariant that termination used to buy.** The old design guaranteed "no
pre-terminal row survives startup unowned" by making every orphan terminal. That
mattered: a ``queued`` orphan is never swept again AND is returned by the
Idempotency-Key lookup, so the doctor's resubmit keeps being handed the dead
job_id and that plan can never be regenerated. The invariant is preserved here,
satisfied by ownership rather than by termination — after the sweep every
pre-terminal row is either scheduled on this process or terminal. Never
queued-and-unowned. ``test_no_pre_terminal_row_is_left_unowned_after_recovery``
asserts exactly that, and ``recover_orphaned_jobs`` re-fails any job it could not
hand to a worker rather than leaving it stuck.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.features.plan_generation.jobs.identity import (
    HEARTBEAT_STALE_SECONDS,
    get_worker_id,
)

logger = logging.getLogger(__name__)

# Pre-terminal states a job can be interrupted in.
#
# `approving` is deliberately NOT here and must never be added. An approving job
# has already PAID for its generation and carries the finished plan on the row;
# re-queueing it would buy a second frontier-tier generation for one clinical
# request and could write the plan twice. Its interruption is repaired by
# `recover_stuck_approvals` below, which never re-runs anything.
_ORPHAN_STATUSES = ("queued", "running")

# How long a `succeeded -> approving` claim may stand before it is treated as a
# crashed approval rather than a live one. The claim is held for the duration of
# ONE approve request (claim -> write_approved_plan -> mark_approved), and that
# request is itself bounded by the gateway's own timeout; ten minutes is far
# outside any of it, so the sweep can never race a request that is still
# running.
APPROVAL_CLAIM_STALE_SECONDS = 600

# How many times a job may be started before it is declared poison. A job that
# reliably kills the process would otherwise resurrect itself on every boot and
# crash-loop the container.
MAX_ATTEMPTS = 3

# Terminal message when resumption is exhausted — English, matching the other
# job-failure codes (JOB_TIMEOUT / UNEXPECTED_ERROR). Per-user localization of
# job-failure text is a separate, system-wide concern.
_RECOVERY_MESSAGE = "Interrupted by a server restart; please retry."

ScheduleFn = Callable[[str, dict], Any]


@dataclass
class RecoveryResult:
    """What one orphan sweep actually did — returned so the caller can log and
    assert on it instead of trusting a bare count."""

    resumed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    left_alive: list[str] = field(default_factory=list)
    # Not terminal: queued again, waiting for the AI service with a backoff
    # (ai_service_wait), resumed by the dispatcher's poll.
    waiting: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.resumed) + len(self.failed)


@dataclass
class ApprovalRecoveryResult:
    """What the approving-claim sweep did, per job, so a caller can assert on it.

    ``completed`` — the plan was already committed; the approval was finished
    forward onto that exact plan.
    ``released``  — no plan was written; the claim went back to `succeeded` so
    the doctor can approve or reject again.
    ``left_alive``— the claim is young enough to belong to a live request.
    ``undatable`` — no `approval_claimed` event, so the claim's age is unknown
    and acting on it would be a guess.
    """

    completed: list[str] = field(default_factory=list)
    released: list[str] = field(default_factory=list)
    left_alive: list[str] = field(default_factory=list)
    undatable: list[str] = field(default_factory=list)
    # A row this slot could not read (undecryptable result, a corrupt row). It
    # is skipped and named; it no longer stops the sweep for every other
    # approval and for the completion notices after it (ledger OM-11).
    unreadable: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.completed) + len(self.released)


def _stale_cutoff() -> datetime:
    return datetime.now(timezone.utc) - timedelta(seconds=HEARTBEAT_STALE_SECONDS)


def _as_aware(value: datetime | None) -> datetime | None:
    """SQLite round-trips DateTime(timezone=True) as naive. Compare in UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _recovery_event(db, job_id, from_state, to_state, event_type, meta=None):
    """§22.2: expired-lease/shutdown recovery MUST carry a durable audit event,
    committed with the state change (same session, same transaction)."""
    from app.models.plan_generation_event import PlanGenerationEvent

    db.add(
        PlanGenerationEvent(
            job_id=job_id,
            from_state=from_state,
            to_state=to_state,
            event_type=event_type,
            meta=meta,
        )
    )


def release_jobs_for_shutdown(db: Session, *, worker_id: str | None = None) -> int:
    """Hand this worker's in-flight jobs back to the queue before the process dies.

    Called from the graceful-shutdown sequence BEFORE the DB engine is disposed —
    the release needs a working connection. Returns rows released.

    The attempt is deliberately NOT consumed: a deploy is not the job's fault, and
    charging it an attempt would let three routine deploys exhaust MAX_ATTEMPTS and
    terminally fail a plan that never actually misbehaved.
    """
    from app.models.plan_generation_job import PlanGenerationJob

    from app.features.plan_generation.jobs.recovery_budget import SHUTDOWN_RELEASE_EVENT

    me = worker_id or get_worker_id()
    ids = [
        row.id
        for row in db.query(PlanGenerationJob.id)
        .filter(
            PlanGenerationJob.status.in_(_ORPHAN_STATUSES),
            PlanGenerationJob.worker_id == me,
        )
        .with_for_update()
        .all()
    ]
    released = 0
    if ids:
        released = (
            db.query(PlanGenerationJob)
            .filter(PlanGenerationJob.id.in_(ids), PlanGenerationJob.worker_id == me)
            .update(
                {
                    "status": "queued",
                    "progress_step": "awaiting_restart",
                    "worker_id": None,
                    "heartbeat_at": None,
                },
                synchronize_session=False,
            )
        )
    # §22.6/§22.2: the audit event commits with the change, and only for the
    # rows THIS call released. The event is also what keeps the release off
    # the job's claim budget (recovery_budget.FREE_CLAIM_EVENTS); tagging every
    # queued/awaiting_restart row, as before, handed other processes' jobs free
    # claims.
    for released_id in ids:
        _recovery_event(
            db,
            released_id,
            "running|queued",
            "queued",
            SHUTDOWN_RELEASE_EVENT,
            meta={"worker_id": me},
        )
    db.commit()
    if released:
        logger.warning(
            "[WARN] Released %d in-flight plan job(s) back to the queue for the "
            "next process (worker=%s)",
            released,
            me,
        )
    return released


def recover_orphaned_jobs(
    db: Session,
    *,
    worker_id: str | None = None,
    schedule: ScheduleFn | None = None,
    statuses: tuple[str, ...] = _ORPHAN_STATUSES,
) -> RecoveryResult:
    """Resume every genuinely orphaned plan job; terminally fail the exhausted ones.

    ``schedule`` receives ``(job_id, {})`` and hands the job to a worker. When
    it is None the jobs are re-queued and the dispatcher's queue poll claims
    them; nothing here fails a job (owner decision NEVER-FAIL-TRANSIENT): an
    orphan out of claims, or out of continuation time, waits for the AI service
    with a backoff (ai_service_wait).

    ``statuses`` narrows which pre-terminal states are swept. The periodic
    watchdog, its only caller, passes ``("running",)``: the dispatcher starts
    at boot unconditionally and claims every queued row, and
    sweeping queued rows rewrote jobs waiting on the other instance to
    "resuming_after_restart", a false statement to the doctor watching them
    (review §2). A `running` row whose owner has gone silent is the one state
    nothing else can rescue.

    It narrows the CANDIDATE query only. Both write-time guards keep asserting
    the full ``_ORPHAN_STATUSES`` set, because their job is a different one — to
    refuse a row whose true owner reached a TERMINAL state while this sweep was
    deciding — and narrowing them would not make that refusal any stronger.
    """
    from app.models.plan_generation_job import PlanGenerationJob

    me = worker_id or get_worker_id()
    cutoff = _stale_cutoff()
    result = RecoveryResult()
    from app.features.plan_generation.infrastructure.job_deadline import expire_due_jobs
    result.failed.extend(expire_due_jobs(db))
    db.commit()
    audits: list[tuple[str, str, str]] = []

    # The columns this decides on, never whole rows: an entity decrypts every
    # payload, result and checkpoint, and one row this slot cannot decrypt made
    # every sweep raise, stopping recovery for every job (review M2).
    candidates = (
        db.query(
            PlanGenerationJob.id,
            PlanGenerationJob.status,
            PlanGenerationJob.worker_id,
            PlanGenerationJob.heartbeat_at,
            PlanGenerationJob.attempt_count,
            PlanGenerationJob.progress_step,
        )
        .filter(PlanGenerationJob.status.in_(statuses))
        .all()
    )

    for row in candidates:
        heartbeat = _as_aware(row.heartbeat_at)

        # Positive evidence of life: SOMEONE is beating for this row right now.
        # Overlapped recycle — leave it strictly alone.
        #
        # Owner-agnostic, as this module's contract above already states ("A row
        # is treated as orphaned only when it is unowned ... or its heartbeat has
        # gone stale"). The test used to read `worker_id != me`, which restricted
        # the liveness evidence to OTHER processes. At startup that is
        # unreachable — `get_worker_id` mints a fresh uuid4 per process, so no
        # surviving row can be owned by the booting worker — but it is exactly
        # wrong once this sweep runs PERIODICALLY inside a live process: every
        # job this process is generating right now is owned by `me` and beating,
        # and would have been re-queued and generated a second time.
        if bool(row.worker_id) and heartbeat is not None and heartbeat > cutoff:
            result.left_alive.append(row.id)
            continue
        if schedule is None and row.status == "queued" and not row.worker_id:
            # Already where it belongs: queued and unowned, claimed by the
            # dispatcher's queue poll. Without a scheduler there is nothing to
            # hand it to and nothing to repair.
            result.left_alive.append(row.id)
            continue

        from app.features.plan_generation.jobs.recovery_budget import (
            boundary_count,
            episode_started_at,
            free_claims,
            wall_seconds_remaining,
        )

        # This episode's handoffs and wall clock: a doctor's retry starts both.
        continuations = boundary_count(db, row.id)
        attempts = max(0, (row.attempt_count or 0) - free_claims(db, row.id))
        continuation_expired = bool(
            continuations and wall_seconds_remaining(episode_started_at(db, row.id)) <= 0
        )

        # GUARDED, NOT BY PRIMARY KEY.
        #
        # This loop SELECTs its candidates and then wrote them with
        # `row.status = ...`, which SQLAlchemy emits as
        # `UPDATE ... WHERE id = ?` -- no status guard, no worker guard. Anything
        # the TRUE OWNER commits between this sweep's SELECT and its COMMIT was
        # clobbered. Proven by probe: a committed `succeeded` row was rewritten
        # to `queued` with `result_json` still populated and re-scheduled -- a
        # second full paid generation for one clinical request -- and, on the
        # exhausted branch, a finished plan was reported to the doctor as failed.
        #
        # It is reachable without exotic timing: `_heartbeat_loop` swallows DB
        # errors and continues without beating, so a lapsed heartbeat is not
        # evidence the worker died.
        #
        # Each transition is now a single conditional UPDATE that re-asserts the
        # orphan status at write time, and the event and the result list are
        # recorded ONLY if the update actually applied. A job that finished under us is left exactly
        # as its owner left it.
        if attempts >= MAX_ATTEMPTS or continuation_expired:
            # NOTHING IS FAILED HERE ANY MORE (owner decision 2026-10-04,
            # NEVER-FAIL-TRANSIENT c13/c14). A job whose claims kept dying, or
            # whose bounded continuation time ran out, is a process or capacity
            # problem, not the patient's: it waits for the AI service with a
            # backoff, resumes on its own, and replays every completed call. A
            # crash-looping job is still slowed (the backoff reaches 300 s) and
            # the operator is alerted once the waits are sustained
            # (ai_service_wait.OPERATOR_ALERT_AFTER_WAITS); the doctor sees
            # progress, never an error.
            from app.features.plan_generation.jobs.ai_service_wait import move_to_waiting

            code = "CANDIDATE_JOB_BUDGET_EXHAUSTED" if continuation_expired else "PROCESS_RESTART"
            moved = move_to_waiting(
                db,
                job_id=row.id,
                code=code,
                from_statuses=_ORPHAN_STATUSES,
                guard=(
                    PlanGenerationJob.worker_id == row.worker_id,
                    PlanGenerationJob.heartbeat_at == row.heartbeat_at,
                    PlanGenerationJob.attempt_count == row.attempt_count,
                ),
            )
            if moved:
                if attempts >= MAX_ATTEMPTS:
                    logger.error(
                        "plan_job_orphan_claims_exhausted_waiting job_id=%s attempts=%s "
                        "operator_alert=crash_loop - resuming after backoff",
                        row.id,
                        attempts,
                    )
                result.waiting.append(row.id)
            else:
                result.left_alive.append(row.id)
            continue

        applied = (
            db.query(PlanGenerationJob)
            .filter(
                PlanGenerationJob.id == row.id,
                PlanGenerationJob.status.in_(_ORPHAN_STATUSES),
                # The stale SELECT is not a lease. A live owner can renew its
                # heartbeat (or a competing recovery can claim it) before this
                # UPDATE. Compare the complete observation at write time.
                PlanGenerationJob.worker_id == row.worker_id,
                PlanGenerationJob.heartbeat_at == row.heartbeat_at,
                PlanGenerationJob.attempt_count == row.attempt_count,
            )
            .update(
                {
                    PlanGenerationJob.status: "queued",
                    PlanGenerationJob.progress_step: row.progress_step
                    if row.status == "queued" and continuations
                    else "resuming_after_restart",
                    PlanGenerationJob.error_code: None,
                    PlanGenerationJob.error_message: None,
                    PlanGenerationJob.completed_at: None,
                    PlanGenerationJob.worker_id: None,
                    PlanGenerationJob.heartbeat_at: None,
                },
                synchronize_session=False,
            )
        )
        if applied:
            _recovery_event(
                db,
                row.id,
                "running|queued",
                "queued",
                "orphan_readopted",
                # The dead claim's last beat closes its share of the
                # generation clock (recovery_budget.generation_seconds_spent,
                # register RC-3): the time it lay dead is not generation.
                meta={
                    "attempts": attempts,
                    "last_heartbeat_at": heartbeat.isoformat() if heartbeat else None,
                },
            )
            result.resumed.append(row.id)
        else:
            # It reached a terminal state while this sweep was deciding. That is
            # the owner completing normally, not an orphan -- and re-queuing it
            # would bill a second generation for one clinical request.
            result.left_alive.append(row.id)

    db.commit()
    _audit_recovery_failures(db, audits)

    # Hand the resumed jobs to the worker only after the re-queue is committed, so
    # a worker that claims instantly cannot race the transaction that freed it.
    # No payload: the worker reads it from the row it claims.
    # With no scheduler the re-queued rows are claimed by the dispatcher's own
    # queue poll (worker._queued_jobs): a queued, unowned row is no longer the
    # stuck-job trap it was before that poll existed, so it is not failed.
    for job_id in list(result.resumed) if schedule is not None else []:
        try:
            schedule(job_id, {})  # type: ignore[misc]
        except Exception:
            # c15: an unschedulable hand-off is not the patient's failure. The
            # row is already queued and unowned, and the dispatcher's poll
            # claims queued rows on its own (worker._queued_jobs); it waits
            # with a backoff instead of being failed.
            logger.exception(
                "Failed to schedule resumed plan job %s; it waits for the dispatcher", job_id
            )
            result.resumed.remove(job_id)
            from app.features.plan_generation.jobs.ai_service_wait import move_to_waiting

            if move_to_waiting(
                db, job_id=job_id, code="PROCESS_RESTART", from_statuses=("queued",),
                guard=(PlanGenerationJob.worker_id.is_(None),),
            ):
                result.waiting.append(job_id)
            else:
                # Claimed or finished by its owner while this was deciding.
                result.left_alive.append(job_id)

    if result.resumed or result.failed or result.waiting:
        logger.warning(
            "[WARN] Plan job restart recovery: resumed=%d waiting=%d failed=%d left_alive=%d (worker=%s)",
            len(result.resumed),
            len(result.waiting),
            len(result.failed),
            len(result.left_alive),
            me,
        )
    return result


def _audit_recovery_failures(db: Session, failures: list[tuple[str, str, str]]) -> None:
    """One `generation_failed` row in ai_audit_logs per job this sweep failed.

    Every worker failure path writes one (jobs/failure_audit.py); the recovery
    paths -- PROCESS_RESTART and CANDIDATE_JOB_BUDGET_EXHAUSTED -- wrote none,
    so the medico-legal ledger could not say that a generation was attempted
    for the patient or why it ended (ledger OM-10). Written after the state
    commit, from the row's own patient and doctor (never the encrypted
    payload). Best-effort: a failed audit write never undoes a recovery.
    """
    if not failures:
        return
    from app.features.plan_generation.jobs.failure_audit import write_failure_audit
    from app.models.plan_generation_job import PlanGenerationJob

    for job_id, code, message in failures:
        try:
            subject = (
                db.query(PlanGenerationJob.patient_id, PlanGenerationJob.doctor_id)
                .filter(PlanGenerationJob.id == job_id)
                .one()
            )
            write_failure_audit(
                db,
                payload={"patient_id": subject.patient_id, "doctor_id": subject.doctor_id},
                job_id=job_id,
                code=code,
                message=message,
            )
        except Exception as exc:  # noqa: BLE001 - the recovery itself stands
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            logger.error(
                "plan_job_recovery_failure_audit_failed job_id=%s error_type=%s",
                job_id,
                type(exc).__name__,
            )


def _force_fail(db: Session, job_id: str) -> bool:
    """Terminal-fail a job that could not be handed to a worker.

    Never leave it queued-and-unowned: the Idempotency-Key lookup would keep
    returning the dead job_id and the doctor could never regenerate that plan.
    """
    from app.models.plan_generation_job import PlanGenerationJob

    # GUARDED, like every other transition in this module (astra A05-2,
    # ledger OM-12). This runs after the re-queue committed, so a dispatcher in
    # any process may already have claimed the row, or its owner finished it.
    # By id alone this overwrote a concurrent success or terminal state with
    # PROCESS_RESTART. Only the state the re-queue left -- queued and unowned --
    # is failed here; anything else belongs to whoever moved it.
    _n = (
        db.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.id == job_id,
            PlanGenerationJob.status == "queued",
            PlanGenerationJob.worker_id.is_(None),
        )
        .update(
            {
                "status": "failed",
                # The stage reached is preserved; "status" carries the failure.
                "error_code": "PROCESS_RESTART",
                "error_message": _RECOVERY_MESSAGE,
                # A retried job's earlier trace is not this failure's.
                "failure_trace_json": None,
                "completed_at": datetime.now(timezone.utc),
                "worker_id": None,
                "heartbeat_at": None,
            },
            synchronize_session=False,
        )
    )
    if _n:
        _recovery_event(db, job_id, "queued", "failed", "unschedulable_force_failed")
    db.commit()
    if _n:
        _audit_recovery_failures(db, [(job_id, "PROCESS_RESTART", _RECOVERY_MESSAGE)])
    return bool(_n)


def _approval_claimed_at(db: Session, job_id: str) -> datetime | None:
    """When this job's `succeeded -> approving` claim was taken.

    `claim_for_approval` writes the `approval_claimed` event inside the same
    transaction as the status flip, so the event IS the claim's timestamp. There
    is no column for it on the job row, and inventing one from `completed_at`
    would date the claim to when the job SUCCEEDED — a plan can sit succeeded
    for days before a doctor opens it, which would make every fresh claim look
    ancient and let the sweep race a live approval.
    """
    from app.models.plan_generation_event import PlanGenerationEvent

    row = (
        db.query(PlanGenerationEvent.at)
        .filter(
            PlanGenerationEvent.job_id == job_id,
            PlanGenerationEvent.event_type == "approval_claimed",
        )
        .order_by(PlanGenerationEvent.id.desc())
        .first()
    )
    return _as_aware(row[0]) if row is not None else None


def _canonical(value: Any) -> str | None:
    """A stable string for one plan payload as the plan row stores it, or None.

    The writer stores the job result without its signed artifact and, for a
    three-layer plan, adds its delivery approval block in the same transaction
    (plan_writer.py). Both sides drop both, so a job's result and the plan it
    wrote compare equal (review M4).
    """
    import json

    from app.features.plan_generation.infrastructure.plan_writer import (
        DELIVERY_APPROVAL_KEY,
        _without_artifact,
    )

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, dict) or not value:
        return None
    stored = {k: v for k, v in _without_artifact(value).items() if k != DELIVERY_APPROVAL_KEY}
    return json.dumps(stored, sort_keys=True, ensure_ascii=False, default=str)


def _committed_plan_for(db: Session, row) -> int | None:
    """The `rehab_plans` row this job's approval already committed, or None.

    `rehab_plans` carries no job id — the same gap `SqlPlanWriter
    ._resolve_ledger_plan_id` records for the evidence ledger — so the link has
    to be made from what the writer actually stored. `SqlPlanWriter` copies the
    job's `result_json` into `rehab_plans.ai_raw_response` without the artifact
    and adds only its delivery block (`_canonical` drops both), and every
    generation's result carries a unique completion instant and a unique
    evidence-ledger UUID (`worker._outcome_to_result`). So an approved plan for
    the same patient, doctor and clinic whose stored payload is otherwise
    identical to this job's result was written from THIS job, and nothing else
    could have written it.

    A plan another job already points at is excluded outright: whatever it
    contains, it is not this job's to adopt. Anything short of an exact match
    returns None, because the failure mode of guessing is handing the doctor a
    different generation's plan under this job's id.
    """
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.rehab_plan import RehabPlan

    fingerprint = _canonical(row.result_json)
    if fingerprint is None or row.patient_id is None:
        return None

    claimed = {
        plan_id
        for (plan_id,) in db.query(PlanGenerationJob.plan_id)
        .filter(PlanGenerationJob.plan_id.isnot(None))
        .all()
    }
    candidates = (
        db.query(RehabPlan.id, RehabPlan.ai_raw_response)
        .filter(
            RehabPlan.patient_id == row.patient_id,
            RehabPlan.doctor_id == row.doctor_id,
            RehabPlan.clinic_id == row.clinic_id,
            RehabPlan.is_approved.is_(True),
        )
        .order_by(RehabPlan.id)
        .all()
    )
    for plan_id, raw in candidates:
        if plan_id in claimed:
            continue
        if _canonical(raw) == fingerprint:
            return int(plan_id)
    return None


def recover_stuck_approvals(db: Session) -> ApprovalRecoveryResult:
    """Resolve approvals that died mid-flight, forward or backward by evidence.

    Approval is three commits — claim `approving`, commit the plan, mark the job
    approved — and only the first two are protected by anything. A process death
    between the second and the third parks the job in `approving` for good:
    `ApprovePlanUseCase` requires `succeeded`, `RejectPlanUseCase` requires
    `succeeded` or `running`, and the orphan sweep does not (and must not) touch
    `approving`. The doctor can neither approve nor reject, and the plan that
    WAS committed is orphaned — no job row points at it.

    Neither resolution may invent work:

      * the generation is already paid for and its result is on the row, so this
        never re-queues and never re-runs anything;
      * the plan may already be committed, so this never writes a plan. When one
        exists it is ADOPTED (`plan_id` set to it) rather than recreated; when
        none exists the claim is simply released.

    Both writes re-assert `status == 'approving'` at write time, so an approval
    that completed while this sweep was deciding is left exactly as its own
    request left it.
    """
    from app.models.plan_generation_job import PlanGenerationJob

    result = ApprovalRecoveryResult()
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=APPROVAL_CLAIM_STALE_SECONDS)

    # Ids and the columns the decision needs, never whole rows: an entity
    # decrypts every payload, result and checkpoint, and one approving row this
    # slot could not decrypt made every sweep raise -- recovery of every other
    # approval and the completion-notice reconcile behind it stopped with it
    # (ledger OM-11, review C6-4). Each row is decided on its own.
    candidates = (
        db.query(
            PlanGenerationJob.id,
            PlanGenerationJob.patient_id,
            PlanGenerationJob.doctor_id,
            PlanGenerationJob.clinic_id,
        )
        .filter(PlanGenerationJob.status == "approving")
        .all()
    )
    for candidate in candidates:
        try:
            _recover_one_approval(db, candidate, cutoff, result)
        except Exception as exc:  # noqa: BLE001 - one row never stops the sweep
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            result.unreadable.append(candidate.id)
            logger.error(
                "plan_job_approval_recovery_row_skipped job_id=%s error_type=%s",
                candidate.id,
                type(exc).__name__,
            )

    db.commit()

    if result.completed or result.released or result.unreadable:
        logger.warning(
            "[WARN] Stuck approval recovery: completed=%d released=%d left_alive=%d "
            "undatable=%d unreadable=%d",
            len(result.completed),
            len(result.released),
            len(result.left_alive),
            len(result.undatable),
            len(result.unreadable),
        )
    return result


def _recover_one_approval(db: Session, candidate, cutoff: datetime, result) -> None:
    """Resolve one stale approving claim forward or backward (see above)."""
    from types import SimpleNamespace

    from app.features.plan_generation.infrastructure.job_repo import apply_approval
    from app.models.plan_generation_job import PlanGenerationJob

    claimed_at = _approval_claimed_at(db, candidate.id)
    if claimed_at is None:
        result.undatable.append(candidate.id)
        return
    if claimed_at > cutoff:
        result.left_alive.append(candidate.id)
        return

    # The one encrypted column the forward resolution compares, read for
    # this row alone.
    row = SimpleNamespace(
        id=candidate.id,
        patient_id=candidate.patient_id,
        doctor_id=candidate.doctor_id,
        clinic_id=candidate.clinic_id,
        result_json=db.query(PlanGenerationJob.result_json)
        .filter(PlanGenerationJob.id == candidate.id)
        .scalar(),
    )
    plan_id = _committed_plan_for(db, row)
    if plan_id is not None:
        applied = apply_approval(
            db,
            job_id=row.id,
            doctor_id=row.doctor_id,
            clinic_id=row.clinic_id,
            plan_id=plan_id,
            expected_statuses=("approving",),
            event_type="approval_completed_by_recovery",
            event_meta={"recovered": True},
        )
        (result.completed if applied else result.left_alive).append(row.id)
        db.commit()
        return

    applied = (
        db.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.id == row.id,
            PlanGenerationJob.status == "approving",
        )
        .update({PlanGenerationJob.status: "succeeded"}, synchronize_session=False)
    )
    if applied:
        _recovery_event(
            db,
            row.id,
            "approving",
            "succeeded",
            "approval_claim_released_by_recovery",
        )
        result.released.append(row.id)
    else:
        result.left_alive.append(row.id)
    db.commit()


def count_stuck_jobs(db: Session) -> dict[str, int]:
    """Live self-report of job liveness, for /health.

    ``stuck`` is the number the platform must never accumulate: pre-terminal rows
    that are unowned or whose heartbeat has gone stale. A non-zero value means a
    generation is sitting dead in the queue with nothing running it.
    """
    from app.models.plan_generation_job import PlanGenerationJob

    cutoff = _stale_cutoff()
    base = db.query(PlanGenerationJob).filter(PlanGenerationJob.status.in_(_ORPHAN_STATUSES))
    in_flight = base.count()
    stuck = base.filter(
        or_(
            PlanGenerationJob.worker_id.is_(None),
            PlanGenerationJob.heartbeat_at.is_(None),
            PlanGenerationJob.heartbeat_at < cutoff,
        )
    ).count()
    return {"in_flight": in_flight, "stuck": stuck}
