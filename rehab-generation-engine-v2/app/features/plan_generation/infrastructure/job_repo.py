"""SQL implementation of JobRepo."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.core.db_retry import retry_db_outage
from app.core.db_thread import db_in_thread, db_in_thread_released
from app.features.plan_generation.application.ports import (
    AiSuggestedExerciseLog,
    JobListItem,
    JobRecord,
    JobRepo,
)
from app.features.plan_generation.infrastructure.registry_media_projection import bound_registry_ids
from app.models.plan_generation_job import ACTIVE_JOB_STATUSES, AiSuggestedExercise, PlanGenerationJob
from app.models.plan_generation_episode import EPISODE_OPEN, PlanGenerationEpisode
from app.services import generation_episode

from .job_deadline import deadline_for_row, expire_due_jobs, expired_predicate, parse_deadline

logger = logging.getLogger(__name__)


def _later_work_holds_the_question():
    """SQL: a LATER episode of this job's patient (same clinic) holds work.

    Work is any job that is not failed or cancelled: one still generating or
    approving, a plan awaiting review, an approved or rejected plan, a hold
    for clinician input. A newer episode with no job yet is held too: its job
    is being admitted. Only a newer episode whose every attempt failed or was
    cancelled holds nothing (register C7-1).
    """
    own = aliased(PlanGenerationEpisode)
    later = aliased(PlanGenerationEpisode)
    later_job = aliased(PlanGenerationJob)
    any_job = aliased(PlanGenerationJob)
    productive = exists().where(
        later_job.episode_id == later.id,
        later_job.status.notin_(generation_episode.UNPRODUCTIVE_JOB_STATUSES),
    )
    no_job_yet = ~exists().where(any_job.episode_id == later.id)
    return (
        exists()
        .where(
            own.id == PlanGenerationJob.episode_id,
            later.patient_id == own.patient_id,
            later.clinic_id == own.clinic_id,
            later.sequence > own.sequence,
            or_(productive, no_job_yet),
        )
        .correlate(PlanGenerationJob)
    )


def _episode_still_answers_the_question():
    """SQL: this job's episode is the patient's current one for review/approval.

    Open, or superseded/exhausted only by newer episodes that produced nothing.
    Every web Generate opens a new episode and supersedes the last
    (request_receipts: an Idempotency-Key forces a fresh episode), so a newer
    submission that FAILED used to make every earlier good plan unapprovable
    (live: patient 142, plans 8920ff70 and aa5dd9c5 stranded behind failed
    df81cf0a). Supersession binds only once the successor holds work.
    """
    own = aliased(PlanGenerationEpisode)
    return or_(
        exists()
        .where(
            own.id == PlanGenerationJob.episode_id,
            own.patient_id == PlanGenerationJob.patient_id,
            own.clinic_id == PlanGenerationJob.clinic_id,
            own.status == EPISODE_OPEN,
        )
        .correlate(PlanGenerationJob),
        and_(
            exists()
            .where(
                own.id == PlanGenerationJob.episode_id,
                own.patient_id == PlanGenerationJob.patient_id,
                own.clinic_id == PlanGenerationJob.clinic_id,
                own.status.in_(generation_episode.REINSTATABLE_EPISODE_STATUSES),
            )
            .correlate(PlanGenerationJob),
            ~_later_work_holds_the_question(),
        ),
    )


def _episode_status_projection():
    """Read episode and job state in one authorized database snapshot.

    The status is the episode's EFFECTIVE status for this job: an episode
    superseded or exhausted only by newer episodes that produced nothing still
    answers the patient's question, so it reads `open` (register C7-1). The
    web review gate and the approval use case key on exactly this value.
    """
    status = select(PlanGenerationEpisode.status).where(
        PlanGenerationEpisode.id == PlanGenerationJob.episode_id,
        PlanGenerationEpisode.patient_id == PlanGenerationJob.patient_id,
        PlanGenerationEpisode.clinic_id == PlanGenerationJob.clinic_id,
    ).correlate(PlanGenerationJob).scalar_subquery()
    return case(
        (PlanGenerationJob.episode_id.is_(None), None),
        (_episode_still_answers_the_question(), EPISODE_OPEN),
        else_=func.coalesce(status, "unavailable"),
    )

# Bounded stale-recovery budget (v1.1 §22.2/§22.8). attempt_count counts CLAIMS
# (mark_running increments it): first claim = 1. A running job may be handed
# back to the queue at a budget boundary while attempt_count < _STALE_MAX_CLAIMS,
# i.e. up to two more claims after the first. The restart sweep bounds an
# interrupted job the same way (jobs/recovery.py MAX_ATTEMPTS) and fails it
# once the budget is spent.
_STALE_MAX_CLAIMS = 3


def _merge_stage_usage(prior: Any, addition: Any) -> dict[str, Any] | None:
    """Sum two attempts' per-stage spend buckets.

    Every value `spend_ledger._aggregate_by_stage` puts in a bucket is a call
    count, a token total, a millisecond total or a dollar amount, so summing is
    the only correct merge across attempts of one job. A non-numeric value could
    only be a shape change, and the later attempt's copy wins rather than being
    silently dropped.
    """
    merged: dict[str, Any] = {
        stage: dict(bucket) for stage, bucket in (prior or {}).items() if isinstance(bucket, dict)
    }
    for stage, bucket in (addition or {}).items():
        if not isinstance(bucket, dict):
            continue
        target = merged.setdefault(stage, {})
        for field, value in bucket.items():
            existing = target.get(field)
            if field == "cost_is_partial":
                # A later known subtotal cannot price an earlier unknown
                # attempt. This warning persists across every merged attempt.
                target[field] = existing is True or value is True
                continue
            numeric = (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and isinstance(existing, (int, float))
                and not isinstance(existing, bool)
            )
            if not numeric:
                target[field] = value
                continue
            total = existing + value
            target[field] = round(total, 6) if isinstance(total, float) else total
    return merged or None


def _add_event(
    db,
    *,
    job_id: str,
    from_state: str,
    to_state: str,
    event_type: str,
    attempt: int | None = None,
    meta: dict | None = None,
) -> None:
    """Append one atomic state/event ledger row (v1.1 §2 + Addendum).

    Called INSIDE the same transaction as the state UPDATE, before its
    commit, so state change and event record commit atomically — the
    Addendum's exact requirement. `meta` is sanitized technical metadata
    (codes, worker ids, attempt numbers); clinical content never enters.
    """
    from app.models.plan_generation_event import PlanGenerationEvent

    if event_type == "enqueued":
        from app.features.plan_generation.infrastructure.clinical_stages import CONTRACT_VERSION

        meta = {**(meta or {}), "clinical_stage_contract": CONTRACT_VERSION}
    if to_state in {"succeeded", "failed", "cancelled", "needs_clinician_input"}:
        from app.features.plan_generation.infrastructure.clinical_stages import (
            finish_clinical_stage,
        )

        finish_clinical_stage(db, job_id, to_state)

    db.add(
        PlanGenerationEvent(
            job_id=job_id,
            from_state=from_state,
            to_state=to_state,
            event_type=event_type,
            attempt=attempt,
            meta=meta,
        )
    )


def claim_fence(job_id: str, worker_id: str | None = None) -> list:
    """SQL predicates naming ONE claim of this job, not merely this process.

    worker_id is per process, so two claims of one job by one process carried
    the same fence: a write still running in an executor thread after its task
    was cancelled passed it once the process re-claimed the job (review F5).
    The claim's attempt_count is the per-claim token. mark_running is its only
    writer and increments it on every claim, and the worker opens the call
    ledger with that number right after a won claim (worker._run_job_inner).
    So inside a run the ledger context names the claim. Outside a run (routes,
    sweeps, tests) there is no ledger context, and the fence is the process id,
    exactly as before.
    """
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.jobs.identity import get_worker_id

    predicates = [PlanGenerationJob.worker_id == (worker_id or get_worker_id())]
    ctx = call_ledger.current() or {}
    if ctx.get("job_id") == job_id and ctx.get("attempt_no"):
        predicates.append(PlanGenerationJob.attempt_count == int(ctx["attempt_no"]))
    return predicates


def claim_is_current(
    db: Session,
    *,
    job_id: str,
    statuses: tuple[str, ...] | None = ("running",),
    exclusive: bool = False,
) -> bool:
    """Whether this claim still owns the job, read FOR SHARE in the caller's transaction.

    For side-table writes (call ledger, evidence ledger, usage rows) that have
    no job-row UPDATE to carry the fence. The shared row lock holds off a
    requeue or re-claim until the caller commits, so the answer cannot go stale
    between this check and the write. statuses=None admits the terminal state
    this claim itself wrote, for the bookkeeping that follows it.

    The lock lasts only until the caller's next commit. log_llm_usage commits
    once per row, so in worker._record_generation_usage it covers the first
    usage row only; the rows after it are written without the hold-off.
    """
    query = db.query(PlanGenerationJob.id).filter(
        PlanGenerationJob.id == job_id, *claim_fence(job_id)
    )
    if statuses:
        query = query.filter(PlanGenerationJob.status.in_(statuses))
    return query.with_for_update(read=not exclusive).first() is not None


def _insert_audit_row(db: Session, entry: Any, job_id: str) -> None:
    """Insert the plan's audit row inside the caller's success transaction.

    An outage propagates unchanged: the terminal write rolls back (taking the
    row with it) and waits the outage out, re-adding it. Any other refusal
    (constraint, trigger, permission) is the mandatory-ledger failure it always
    was: the plan is never offered without its row.
    """
    from sqlalchemy.exc import SQLAlchemyError

    from app.core.db_retry import is_db_outage
    from app.features.plan_generation.domain.errors import LedgerWriteError

    try:
        db.add(entry)
        db.flush()
    except SQLAlchemyError as exc:
        if is_db_outage(exc):
            raise
        raise LedgerWriteError(f"Evidence ledger could not be written for job {job_id}") from exc


# One receipt event type per legacy review action (program C7).
ACTION_RECEIPT_EVENTS = {
    "approve": "approve_receipt",
    "reject": "reject_receipt",
    "edit": "edit_receipt",
}


def action_receipt(
    db: Session, *, job_id: str, action: str, key_sha256: str, doctor_id: int
) -> dict | None:
    """The answer this doctor's Idempotency-Key already received for this job action.

    Receipts are events on the job's own append-only ledger, committed in the
    same transaction as the decision, so a retry after a lost reply is answered
    from PostgreSQL (program C7). meta holds the key's hash, the acting doctor,
    the request's hash and the ids and times of the answer, never clinical
    text. A receipt answers only the doctor who received it, even if the job
    changes hands.
    """
    from app.models.plan_generation_event import PlanGenerationEvent

    row = (
        db.query(PlanGenerationEvent.meta)
        .filter(
            PlanGenerationEvent.job_id == job_id,
            PlanGenerationEvent.event_type == ACTION_RECEIPT_EVENTS[action],
            PlanGenerationEvent.meta["key_sha256"].as_string() == key_sha256,
            PlanGenerationEvent.meta["doctor_id"].as_integer() == doctor_id,
        )
        .order_by(PlanGenerationEvent.id)
        .first()
    )
    return row.meta if row is not None else None


def record_action_receipt(
    db: Session,
    *,
    job_id: str,
    action: str,
    status: str,
    key_sha256: str,
    doctor_id: int,
    request_digest: str,
    response: dict,
) -> None:
    """Write the receipt inside the decision's transaction; the caller commits."""
    _add_event(
        db,
        job_id=job_id,
        from_state=status,
        to_state=status,
        event_type=ACTION_RECEIPT_EVENTS[action],
        meta={
            "key_sha256": key_sha256,
            "doctor_id": doctor_id,
            "request_digest": request_digest,
            "response": response,
        },
    )


def _append_registry_gaps(db: Session, job_id: str, safety: dict[str, Any] | None) -> None:
    """Append review records inside the already won terminal job transaction.

    The job row's UPDATE lock serializes same-job retries. Tenant/Doctor come
    from that row, never generated metadata. No provider call is involved.
    """
    if not safety or safety.get("pipeline") != "three-layer":
        return
    names = safety.get("model_authored_exercises") or []
    if not isinstance(names, list) or any(
        not isinstance(name, str) or not name.strip() for name in names
    ):
        raise ValueError("invalid registry review names")
    if not names:
        return
    job = db.query(PlanGenerationJob).filter(PlanGenerationJob.id == job_id).one()
    existing = {
        name
        for (name,) in db.query(AiSuggestedExercise.name)
        .filter(
            AiSuggestedExercise.plan_job_id == job_id,
            AiSuggestedExercise.clinic_id == job.clinic_id,
            AiSuggestedExercise.doctor_id == job.doctor_id,
        )
        .all()
    }
    keywords = (safety.get("registry_targeting") or {}).get("condition_keywords") or []
    condition = "; ".join(str(word) for word in keywords)[:2048]
    for name in dict.fromkeys(name.strip()[:300] for name in names):
        if name in existing:
            continue
        record = AiSuggestedExerciseLog(
            name=name,
            condition=condition,
            doctor_id=job.doctor_id,
            clinic_id=job.clinic_id,
            plan_job_id=job.id,
        )
        db.add(
            AiSuggestedExercise(
                name=record.name,
                condition=record.condition or None,
                doctor_id=record.doctor_id,
                clinic_id=record.clinic_id,
                plan_job_id=record.plan_job_id,
                status="pending_review",
            )
        )


def _trace_id_from(request_payload: dict) -> str | None:
    """Extract the 32-hex trace id from the W3C carrier in the job payload.

    `traceparent` is `version-traceid-spanid-flags`; the trace id is field 1 and
    is 32 lowercase hex characters. An all-zero id is the W3C "invalid" value
    and is stored as NULL rather than as a string that looks like a real trace.

    Best-effort by design: a malformed or absent carrier must never prevent a
    clinical generation from being enqueued.
    """
    try:
        carrier = (request_payload or {}).get("__trace_context") or {}
        traceparent = str(carrier.get("traceparent") or "")
        parts = traceparent.split("-")
        if len(parts) < 3:
            return None
        trace_id = parts[1].strip().lower()
        if len(trace_id) != 32 or set(trace_id) - set("0123456789abcdef"):
            return None
        if trace_id == "0" * 32:
            return None
        return trace_id
    except Exception:  # noqa: BLE001 - never block an enqueue for telemetry
        return None


def apply_approval(
    db: Session,
    *,
    job_id: str,
    doctor_id: int,
    clinic_id: int,
    plan_id: int,
    expected_statuses: tuple[str, ...] = ("approving",),
    event_type: str = "approved",
    event_meta: dict | None = None,
    commit_on_write: bool = True,
) -> int:
    """The `-> approved` write, as ONE synchronous unit. Returns rows updated.

    Always a compare-and-swap on the approval claim. Unguarded, an approve and
    a reject racing each other could each overwrite the other's terminal state
    after a plan was written (review F5). The live path claims `approving`
    first (claim_for_approval); restart recovery finishes an approval through
    this same transition with the same guard.
    """
    _n = (
        db.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.id == job_id,
            PlanGenerationJob.doctor_id == doctor_id,
            PlanGenerationJob.clinic_id == clinic_id,
            PlanGenerationJob.status.in_(expected_statuses),
        )
        .update(
            {
                "status": "approved",
                "plan_id": plan_id,
                "approved_at": datetime.now(timezone.utc),
                "approved_by_id": doctor_id,
            }
        )
    )
    if _n:
        _add_event(
            db,
            job_id=job_id,
            from_state="|".join(expected_statuses),
            to_state="approved",
            event_type=event_type,
            meta={"plan_id": int(plan_id), **(event_meta or {})},
        )
        from app.services.generation_notifications import close_job_notices

        close_job_notices(db, job_id=job_id, doctor_id=doctor_id)
        # Close the episode with the plan that answered it. An episode left
        # open after acceptance still has an attempt to spend, and spending
        # it would generate a second plan against a question already
        # answered -- the conflicting active versions v7 section 20 forbids.
        job = db.query(PlanGenerationJob).filter(PlanGenerationJob.id == job_id).first()
        if job is not None and job.episode_id is not None:
            episode = (
                db.query(PlanGenerationEpisode)
                .filter(PlanGenerationEpisode.id == job.episode_id)
                .first()
            )
            if episode is not None and episode.status == EPISODE_OPEN:
                generation_episode.record_acceptance(db, episode=episode, plan_id=plan_id)
            elif (
                episode is not None
                and episode.status in generation_episode.REINSTATABLE_EPISODE_STATUSES
            ):
                # The claim admitted it because no newer episode held work
                # (C7-1): this plan answers the question, and the newer
                # episodes that produced nothing close behind it.
                generation_episode.record_reinstated_acceptance(
                    db, episode=episode, plan_id=plan_id
                )
    db.commit() if commit_on_write else db.flush()
    return int(_n)


class SqlJobRepo(JobRepo):
    def __init__(self, db: Session, *, commit_on_write: bool = True):
        self._db = db
        self._commit_on_write = commit_on_write
        # The attempt number of the claim this repository won (mark_running):
        # the claim's lease token and its call-ledger attempt. None until then.
        self.claimed_attempt: int | None = None

    def _finish_approval_write(self) -> None:
        """Legacy writes commit; composite approval/media transactions only flush."""
        if self._commit_on_write:
            self._db.commit()
        else:
            self._db.flush()

    async def create(
        self,
        *,
        doctor_id: int,
        clinic_id: int,
        request_payload: dict[str, Any],
        request_hash: str,
        fresh_submission: bool = False,
    ) -> JobRecord:
        job_id = uuid.uuid4().hex
        patient_id = request_payload.get("patient_id")
        document_id = request_payload.get("document_id")

        def _insert() -> PlanGenerationJob:
            from .admission import require_capacity
            pid = int(patient_id) if patient_id else None

            # v7 section 20: place this request in the right generation
            # EPISODE before the job exists, so "is this a retry or a fresh
            # look?" is answered once, at the only moment it can be. Without
            # this the second attempt at one clinical question is
            # indistinguishable from a new request -- billed again, and
            # producing a candidate plan that competes with the first.
            #
            # A job with no patient cannot belong to a clinical episode, so it
            # is left unlinked rather than given a fabricated one.
            episode_id: int | None = None
            attempt_index: int | None = None
            if pid is not None:
                from .unresolved_dispatch import release_patient_for_new_intent
                generation_episode._lock_patient_for_episode(self._db, patient_id=pid)
                # Prior provider work that may still be in flight, or a
                # confirmed answer awaiting its Retry, holds the patient. Work
                # past its deadline is recorded abandoned on its dead job, in
                # this transaction, and the new intent proceeds.
                if release_patient_for_new_intent(
                    self._db, patient_id=pid, clinic_id=clinic_id, released_by_job_id=job_id
                ) is not None:
                    raise generation_episode.GenerationEpisodeInFlight(
                        "Prior provider work for this patient requires reconciliation"
                    )
                episode, attempt_index, _ = generation_episode.open_or_join(
                    self._db,
                    patient_id=pid,
                    clinic_id=clinic_id,
                    user_id=doctor_id,
                    force_fresh=fresh_submission,
                )
                episode_id = episode.id

            # Patient/episode locks precede global capacity serialization. All
            # tentative episode changes roll back if capacity is refused.
            require_capacity(self._db, clinic_id=clinic_id)
            job = PlanGenerationJob(
                id=job_id,
                doctor_id=doctor_id,
                clinic_id=clinic_id,
                patient_id=pid,
                document_id=int(document_id) if document_id else None,
                request_payload=request_payload,
                request_hash=request_hash,
                generation_strategy=request_payload.get("generation_strategy"),
                generation_deadline_at=(
                    parse_deadline(request_payload["generation_deadline_at"])
                    if request_payload.get("generation_deadline_at") is not None else None
                ),
                status="queued",
                progress_step="queued",
                episode_id=episode_id,
                attempt_index=attempt_index,
                # v1.1 §5 — the technical execution identity, stored beside the
                # business one. The W3C trace context was already propagated
                # (`inject_trace_context` stamps `__trace_context` into the
                # payload, and the worker opens the generation span from it),
                # but it lived inside the ENCRYPTED payload blob: carried, and
                # not addressable by any query.
                #
                # Measured 2026-09-02: the `rehab.generation` span never
                # reaches Application Insights -- 24h, all tables, zero rows --
                # while auto-instrumented SQL and HTTP spans arrive in
                # thousands. So the trace could not be recovered from the
                # vendor either. PostgreSQL is business truth (v1.1 §2); the
                # durable record carries it now.
                trace_id=_trace_id_from(request_payload),
            )
            self._db.add(job)
            # THE JOB ROW MUST REACH THE DATABASE BEFORE ITS FIRST EVENT.
            #
            # `plan_generation_events` has no foreign key to `plan_generation_jobs`
            # (v1132: these tables carry only job_id), so SQLAlchemy's unit of work
            # sees no dependency between the two INSERTs and is free to emit the
            # event first. Its RLS policy admits a row only when its job_id already
            # resolves to a job in `app.clinic_id`, so in that order the insert is
            # refused: "new row violates row-level security policy". Staging,
            # 2026-09-15 — every enqueue 500ed.
            #
            # It passed every test because the policy's first clause allows
            # everything when `app.clinic_id` is unset, which it is on SQLite and
            # in PG tests that do not set it. Engaging RLS is what exposes it.
            self._db.flush()
            _add_event(
                self._db,
                job_id=job_id,
                from_state="created",
                to_state="queued",
                event_type="enqueued",
                attempt=attempt_index,
            )
            # Enqueue receipts and the episode/job must be one transaction.
            # Existing standalone callers retain their commit behavior.
            self._db.commit() if self._commit_on_write else self._db.flush()
            self._db.refresh(job)
            return job

        try:
            row = await db_in_thread(_insert)
        except BaseException:
            await db_in_thread(self._db.rollback)
            raise
        return _to_record(row)

    async def get(self, *, job_id: str, doctor_id: int, clinic_id: int) -> JobRecord | None:
        from app.features.plan_generation.application.generation_condition import (
            CALL_FLOOR_KEY,
            MANUAL_RETRY_EVENT,
            _meta,
        )
        from app.models.plan_generation_event import PlanGenerationEvent
        from app.models.plan_generation_call import PlanGenerationCall

        recorded_calls = (
            select(func.count(PlanGenerationCall.id))
            .where(PlanGenerationCall.job_id == PlanGenerationJob.id)
            .correlate(PlanGenerationJob)
            .scalar_subquery()
        )

        retries = (
            PlanGenerationEvent.job_id == PlanGenerationJob.id,
            PlanGenerationEvent.event_type == MANUAL_RETRY_EVENT,
        )
        # The job's manual retries, counted as requeue_for_manual_retry counts
        # them, inside the same statement (C5; no extra query per poll).
        retries_used = (
            select(func.count(PlanGenerationEvent.id))
            .where(*retries)
            .correlate(PlanGenerationJob)
            .scalar_subquery()
        )
        # ...and the latest one's meta, whose call floor starts the current
        # episode (C2), in the same statement too.
        latest_retry = (
            select(PlanGenerationEvent.meta)
            .where(*retries)
            .order_by(PlanGenerationEvent.id.desc())
            .limit(1)
            .correlate(PlanGenerationJob)
            .scalar_subquery()
        )

        def _query():
            found = (
                self._db.query(PlanGenerationJob, retries_used, latest_retry, recorded_calls, _episode_status_projection())
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.doctor_id == doctor_id,
                    PlanGenerationJob.clinic_id == clinic_id,
                )
                .first()
            )
            if not found:
                return None
            # THE POLL DECRYPTS NO STAGE PAYLOAD (DB-2). Every checkpoint read
            # below sees each entry's plaintext state and only the record of an
            # uncertain dispatch; evidence/registry snapshots and completed
            # answers stay encrypted in their rows.
            from .checkpoint_entries import poll_document

            found[0]._checkpoint_view = poll_document(
                self._db, found[0].id, found[0]._checkpoint_header
            )
            from .unresolved_dispatch import (
                TERMINAL_STATUSES,
                UNRESOLVED_CODES,
                dispatch_disposition,
                has_uncertain_checkpoint,
            )
            recovery_document = None
            historically_settled = False
            disposition = None
            uncertain = (
                (found[0].error_code or "").strip().upper() in UNRESOLVED_CODES
                or has_uncertain_checkpoint(found[0].candidate_checkpoint_json)
            )
            if found[0].status in TERMINAL_STATUSES:
                # Whether its provider work can still be in flight, was never
                # sent, or is abandoned; a pending row alone can decide it.
                disposition = dispatch_disposition(self._db, found[0])
            if found[0].status in TERMINAL_STATUSES and uncertain:
                from .historical_settlement import is_historically_settled
                historically_settled = is_historically_settled(self._db, found[0])
            if found[0].status == "failed" and uncertain:
                from .candidate_checkpoint import recoverable_pending_document
                recovery_document = recoverable_pending_document(self._db, found[0])
            return (*found, recovery_document, historically_settled, disposition)

        row = await db_in_thread(_query)
        if not row:
            return None
        return _to_record(
            row[0],
            manual_retries_used=int(row[1] or 0),
            call_floor=None if row[2] is None else int(_meta(row[2]).get(CALL_FLOOR_KEY) or 0),
            physical_calls_recorded=int(row[3] or 0),
            episode_status=row[4],
            recovery_document=row[5],
            historically_settled=row[6],
            dispatch_disposition=row[7],
        )

    async def poll_fingerprint(
        self, *, job_id: str, doctor_id: int, clinic_id: int
    ) -> tuple | None:
        """Job version plus its retained ledger, in one authorized indexed read.

        Call insertion/finalization does not update the job row. Include the
        exact non-encrypted ledger projection rather than falsely returning 304
        after a reservation or provider outcome changed the response.
        """
        from app.models.plan_generation_call import PlanGenerationCall
        from app.features.plan_generation.infrastructure.stage_timeline import (
            LedgerRows,
            ledger_fingerprint,
            ledger_projection_columns,
        )

        from .unresolved_dispatch import UNRESOLVED_CODES
        recovery_sensitive = and_(
            PlanGenerationJob.status.in_({"failed", "cancelled"}),
            or_(
                PlanGenerationJob.candidate_checkpoint_json.is_not(None),
                func.upper(func.trim(func.coalesce(PlanGenerationJob.error_code, ""))).in_(UNRESOLVED_CODES),
            ),
        )

        def _query() -> tuple | None:
            rows = (
                self._db.query(
                    PlanGenerationJob.status,
                    PlanGenerationJob.progress_step,
                    PlanGenerationJob.updated_at,
                    PlanGenerationJob.edit_count,
                    PlanGenerationJob.worker_id,
                    PlanGenerationJob.heartbeat_at,
                    PlanGenerationJob.media_registry_ids,
                    *ledger_projection_columns(),
                    _episode_status_projection(),
                    recovery_sensitive,
                    PlanGenerationJob.generation_deadline_at,
                    PlanGenerationJob.created_at,
                )
                .outerjoin(PlanGenerationCall, PlanGenerationCall.job_id == PlanGenerationJob.id)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.doctor_id == doctor_id,
                    PlanGenerationJob.clinic_id == clinic_id,
                )
                .order_by(PlanGenerationCall.id.asc())
                .all()
            )
            if not rows:
                return None
            ledger = LedgerRows(
                [row[7:-4] for row in rows if row[7] is not None], read_available=True
            )
            # An ended job's reserved call that never recorded its outcome
            # changes the answer with no write when its in-flight deadline
            # passes (unresolved -> abandoned): validate it before any 304 too.
            held_by_reservation = rows[0][0] in {"failed", "cancelled"} and any(
                entry[5] == "pending" for entry in ledger
            )
            sensitive = bool(rows[0][-3]) or held_by_reservation
            # Liveness is part of what the body states and no write marks its
            # change (a worker that goes silent writes nothing), so the
            # validator carries it: live -> stuck revalidates (HX F-G04).
            liveness, _ = liveness_of(rows[0][0], rows[0][4], rows[0][5])
            from types import SimpleNamespace
            deadline = deadline_for_row(SimpleNamespace(
                generation_deadline_at=rows[0][-2], created_at=rows[0][-1]))
            return (
                *tuple(rows[0][:4]),
                ledger_fingerprint(ledger),
                len(ledger),
                rows[0][-4],
                sensitive,
                liveness,
                rows[0][6],
                deadline.isoformat(),
            )

        return await db_in_thread(_query)

    async def list_for_doctor(
        self,
        *,
        doctor_id: int,
        clinic_id: int,
        status: str | None = None,
        patient_id: int | None = None,
        verdict: str | None = None,
        limit: int = 50,
        offset: int = 0,
        before_created_at: datetime | None = None,
        before_job_id: str | None = None,
    ) -> tuple[list[JobListItem], int, tuple[datetime, str] | None]:
        """Return one bounded, stable page from the doctor's authorized scope.

        ``created_at, id`` is a unique descending order.  A cursor applies a
        keyset boundary to that pair, so rows inserted above the first page do
        not shift later pages as they do with OFFSET pagination.  ``limit + 1``
        is the only over-fetch and is used solely to prove whether a next page
        exists; the extra row is never returned.
        """

        def _query() -> tuple[list[JobListItem], int, tuple[datetime, str] | None]:
            from app.models.doctor_patient import DoctorPatient, active_assignment_filter

            columns = (
                PlanGenerationJob.id,
                PlanGenerationJob.patient_id,
                PlanGenerationJob.status,
                PlanGenerationJob.created_at,
                PlanGenerationJob.verdict,
                PlanGenerationJob.plan_id,
                PlanGenerationJob.progress_step,
                PlanGenerationJob.error_code,
                PlanGenerationJob.error_message,
                # NO ENCRYPTED COLUMN (HX L-36). The queue shows the verdict and
                # the escalation level; both are plain columns every result
                # writer stamps (v1181). Decrypting each row's whole result to
                # read one word cost up to 100 decryptions a page. A row written
                # before v1181 (level NULL, result present) is read below, alone.
                PlanGenerationJob.escalation_level,
                # What each run reached (v1218): the inbox tells a plan from a
                # draft and a technical stop without reading any result.
                PlanGenerationJob.outcome,
                PlanGenerationJob.result_json.isnot(None).label("has_result"),
            )
            base = self._db.query(*columns).filter(
                PlanGenerationJob.doctor_id == doctor_id,
                PlanGenerationJob.clinic_id == clinic_id,
                # Current assignment, not history (A-ISO-1): a discharged or
                # reassigned patient's drafts leave this doctor's queue.
                or_(
                    PlanGenerationJob.patient_id.is_(None),
                    exists().where(
                        active_assignment_filter(doctor_id=doctor_id, clinic_id=clinic_id),
                        DoctorPatient.patient_id == PlanGenerationJob.patient_id,
                    ),
                ),
            )
            if status:
                base = base.filter(PlanGenerationJob.status == status)
            if patient_id is not None:
                base = base.filter(PlanGenerationJob.patient_id == patient_id)
            if verdict:
                base = base.filter(PlanGenerationJob.verdict == verdict)

            # COUNT is over the complete authorized + filtered scope, before a
            # continuation boundary.  Do not use Query.count(), which wraps the
            # entity SELECT (including encrypted payload columns) in a subquery.
            total = int(
                base.with_entities(func.count(PlanGenerationJob.id)).order_by(None).scalar() or 0
            )

            page = base
            if before_created_at is not None and before_job_id is not None:
                page = page.filter(
                    or_(
                        PlanGenerationJob.created_at < before_created_at,
                        and_(
                            PlanGenerationJob.created_at == before_created_at,
                            PlanGenerationJob.id < before_job_id,
                        ),
                    )
                )

            bounded_limit = min(max(limit, 1), 100)
            rows = (
                page.order_by(PlanGenerationJob.created_at.desc(), PlanGenerationJob.id.desc())
                .offset(max(offset, 0))
                .limit(bounded_limit + 1)
                .all()
            )
            has_next = len(rows) > bounded_limit
            rows = rows[:bounded_limit]
            # Rows stored before v1181 carry no plain level: read only theirs.
            legacy_ids = [r.id for r in rows if r.escalation_level is None and r.has_result]
            legacy: dict[str, dict] = {}
            if legacy_ids:
                legacy = {
                    job_id: result
                    for job_id, result in self._db.query(
                        PlanGenerationJob.id, PlanGenerationJob.result_json
                    ).filter(PlanGenerationJob.id.in_(legacy_ids))
                    if isinstance(result, dict)
                }
            items: list[JobListItem] = []
            for row in rows:
                result = legacy.get(row.id)
                items.append(
                    JobListItem(
                        job_id=row.id,
                        patient_id=row.patient_id,
                        status=row.status,
                        created_at=row.created_at.isoformat() if row.created_at else "",
                        verdict=(result.get("verdict") if result else None) or row.verdict,
                        escalation_level=(
                            row.escalation_level
                            if row.escalation_level is not None
                            else (result.get("escalation_level") if result else None)
                        ),
                        plan_id=row.plan_id,
                        progress_step=row.progress_step,
                        error_code=row.error_code,
                        error_message=row.error_message,
                        outcome=row.outcome,
                    )
                )
            next_key = (
                (rows[-1].created_at, rows[-1].id) if has_next and rows[-1].created_at else None
            )
            return items, total, next_key

        return await db_in_thread(_query)

    async def mark_running(
        self, *, job_id: str, step: str | None = None, worker_id: str | None = None
    ) -> bool:
        """Atomically CLAIM a queued job for this worker. Returns whether we got it.

        Guard: only a 'queued' job transitions to 'running'. A cancel that flipped
        the row to 'cancelled' before the worker started must not be resurrected.

        The return value is the point. This used to return None, so a worker that
        lost the claim — because the job was cancelled, or because a second process
        got there first during an overlapped container recycle — learned nothing and
        went on to run a full generation anyway: one job, two Opus bills. The
        UPDATE ... WHERE status='queued' is the atomic compare-and-swap; the rowcount
        is the answer, and the caller must act on it.

        `step=None` leaves the step the requeue wrote (C3: `queued` or
        `resuming_after_restart`) until the pipeline's first report names a
        layer. A failure in between judged no content, and the retry reset
        keys on that step (candidate_checkpoint._PRODUCER).
        """
        from app.features.plan_generation.jobs.identity import get_worker_id

        me = worker_id or get_worker_id()

        def _update() -> bool:
            from app.core.runtime_identity import identity

            now = datetime.now(timezone.utc)
            build = identity()
            if expire_due_jobs(self._db, job_id=job_id, statuses=("queued",)):
                self._db.commit()
                return False
            claimed = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.status == "queued",
                    ~expired_predicate(self._db),
                )
                .update(
                    {
                        "status": "running",
                        **({"progress_step": step} if step is not None else {}),
                        "started_at": now,
                        "worker_id": me,
                        "heartbeat_at": now,
                        "attempt_count": PlanGenerationJob.attempt_count + 1,
                        # D8: the build running THIS attempt (a job can span deploys).
                        **build,
                    },
                    synchronize_session=False,
                )
            )
            if claimed:
                _add_event(
                    self._db,
                    job_id=job_id,
                    from_state="queued",
                    to_state="running",
                    event_type="claimed",
                    meta={"worker_id": me, **build},
                )
                # Read inside the claim's own transaction. A separate read after
                # the commit could fail and fall back to 1, and with the lease
                # fence that would lock the whole run out of its own job.
                self.claimed_attempt = int(
                    self._db.query(PlanGenerationJob.attempt_count)
                    .filter(PlanGenerationJob.id == job_id)
                    .scalar()
                )
            self._db.commit()
            return bool(claimed)

        return await db_in_thread(_update)

    async def heartbeat(self, *, job_id: str, worker_id: str | None = None) -> bool:
        """Refresh this worker's liveness beat. Returns False if we no longer own
        the job (someone reclaimed it, or it reached a terminal state) — the caller
        should stop working rather than finish a job it no longer holds."""
        from app.features.plan_generation.jobs.identity import get_worker_id

        me = worker_id or get_worker_id()
        fence = claim_fence(job_id, me)

        def _update() -> bool:
            updated = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.status == "running",
                    *fence,
                )
                .update(
                    {
                        "heartbeat_at": datetime.now(timezone.utc),
                        # A beat is liveness, not content: it keeps updated_at
                        # (the poll ETag's change marker) where it was, so an
                        # unchanged running job keeps answering 304 (HX F-G04).
                        # The poll's ETag states liveness itself.
                        "updated_at": PlanGenerationJob.updated_at,
                    },
                    synchronize_session=False,
                )
            )
            self._db.commit()
            return bool(updated)

        return await db_in_thread(_update)

    async def update_progress(self, *, job_id: str, step: str, preceding_stopped: bool = False) -> bool:
        """Record the stage reached; return False if the job was cancelled.

        The status guard is what makes cancellation actually STOP the work.
        Cancelling flipped the row to `cancelled` and nothing told the running
        generation, so it continued to completion at frontier rates and only the
        terminal write was fenced out -- the doctor pressed cancel, the screen
        said cancelled, and the tokens kept burning to the end.

        In-process task cancellation alone cannot fix that: gunicorn runs
        WEB_CONCURRENCY workers, each with its own dispatcher, so the DELETE may
        well land in a different process from the one generating. A status check
        at a stage boundary works regardless of which process owns the task, and
        every stage already calls this.
        """

        from app.features.plan_generation.jobs.identity import get_worker_id

        me = get_worker_id()
        fence = claim_fence(job_id, me)

        def _update() -> bool:
            rows = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.status == "running",
                    # FENCED ON THE OWNER, not just on the status.
                    #
                    # The status guard alone cannot see displacement: once
                    # another worker re-claims the row it IS running again, so a
                    # displaced worker's report returned True and it carried on
                    # to the next frontier-rate call -- AND overwrote the live
                    # owner's `progress_step` with its own older stage. Driven
                    # against this repo: worker B wrote `authoring`, displaced
                    # worker A then wrote `evidence`, and the doctor's dial ran
                    # BACKWARD 2/6 -> 0/6 while `liveness` still read `live`.
                    #
                    # Every terminal write here was already worker-fenced; this
                    # was the one write that was not. Returning False makes the
                    # caller stop at the stage boundary, which is exactly what it
                    # already does for a cancelled job -- and it complements the
                    # heartbeat cancel rather than replacing it, because the beat
                    # is blind whenever the database is the thing that failed.
                    *fence,
                )
                .update({"progress_step": step})
            )
            if rows:
                from app.features.plan_generation.infrastructure.clinical_stages import (
                    advance_clinical_stage,
                )

                advance_clinical_stage(self._db, job_id, step, preceding_stopped=preceding_stopped)
            self._db.commit()
            return bool(rows)

        return await db_in_thread(_update)

    async def _terminal_write(self, update: Callable[[], Any], *, label: str) -> Any:
        """One fenced terminal write, waiting out a database blip of up to a
        minute rather than reporting a failed generation (A-DUR-9).

        A failed attempt rolls the session back, so a retry re-runs the whole
        transaction. The UPDATE is fenced, so a retry after an ambiguous commit
        matches nothing and says so instead of writing twice.
        """

        async def attempt() -> Any:
            try:
                return await db_in_thread(update)
            except Exception:
                await db_in_thread(self._db.rollback)
                raise

        return await retry_db_outage(attempt, label=label)

    async def mark_succeeded(
        self,
        *,
        job_id: str,
        result: dict[str, Any],
        worker_id: str | None = None,
        evidence_ledger: Any | None = None,
    ) -> bool:
        """The fenced success write. `evidence_ledger`, the plan's signed audit row
        (ledger_writer.build_ledger_entry), is inserted in THIS transaction, after
        the fenced UPDATE matched: it commits exactly when the success commits and
        is rolled back with it (expired, fenced out, outage, process loss), so no
        audit row ever names a plan no job holds. A row the database refuses for
        any reason other than an outage fails the job closed (LedgerWriteError).
        """
        from app.features.plan_generation.application.generation_completion import (
            record_generation_completion, completion_progress_step,
        )

        completion = record_generation_completion(result)
        progress_step = completion_progress_step("done", "succeeded", completion)
        # Read __meta WITHOUT removing it — the stored result_json must retain
        # __meta.safety (red_flags, allergy_hits, clamps, contraindications) so
        # the doctor's safety-screen UI can render it. `pop` here previously
        # stripped that detail from storage, leaving the UI a dead end.
        meta = (result.get("__meta") or {}) if isinstance(result, dict) else {}
        verdict = (
            meta.get("verdict")
            or (result.get("verdict") if isinstance(result, dict) else None)
            or "proceed"
        )
        from app.features.plan_generation.application.generation_outcome import (
            technical_stop_record,
            terminal_outcome,
        )

        # THE OUTCOME IS WRITTEN WITH THE RESULT (ROOT-LEDGER S2): computed once
        # from the result this UPDATE stores (its completion evidence stamped
        # above) and persisted in the same fenced write; every reader reads the
        # column. A technical-stop draft stays `succeeded` (the saved draft) but
        # its row names the stop: never a bare success to a reader of the row.
        _outcome = terminal_outcome(result if isinstance(result, dict) else None)
        _stop = technical_stop_record(result if isinstance(result, dict) else None)
        _stop_columns = (
            {"error_code": _stop[0], "failure_class": _stop[1]} if _stop
            else {"error_code": None, "failure_class": None}
        )

        # Guard: only a 'running' job reaches a terminal success. If a cancel
        # or reject flipped the row mid-flight, the still-running worker's write
        # becomes a no-op (the worker keeps running but cannot clobber the
        # cancellation).
        # §22.1 zombie fencing (added 2026-09-01, found by inspection the same
        # day stale-requeue recovery landed): a requeued job re-claimed by
        # worker B returns to 'running', so a paused-then-woken worker A that
        # passed only the status guard could clobber B's attempt. worker_id is
        # per-process (host:pid:uuid8), stamped at claim; a stale process fails
        # the equality and its UPDATE matches ZERO rows — rejected atomically
        # by PostgreSQL, exactly as the architecture requires.
        from app.features.plan_generation.jobs.identity import get_worker_id

        _me = worker_id or get_worker_id()
        _fence = claim_fence(job_id, _me)
        # The pushes staged by the attempt that commits (a retried write
        # stages afresh), delivered once the commit has landed (E2-7).
        _pushes: list[tuple[int, int]] = []

        def _update() -> bool:
            _pushes.clear()
            if expire_due_jobs(self._db, job_id=job_id, statuses=("running",), guard=_fence):
                self._db.commit()
                return False
            _n = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.status == "running",
                    *_fence,
                    ~expired_predicate(self._db),
                )
                .update(
                    {
                        "status": "succeeded",
                        "progress_step": progress_step,
                        "result_json": result,
                        "outcome": _outcome,
                        "verdict": verdict,
                        "escalation_level": result_escalation_level(result),
                        "media_registry_ids": bound_registry_ids(result),
                        "completed_at": datetime.now(timezone.utc),
                        "input_tokens": meta.get("input_tokens"),
                        "output_tokens": meta.get("output_tokens"),
                        "cache_read_tokens": meta.get("cache_read_tokens"),
                        "estimated_cost_usd": meta.get("estimated_cost_usd"),
                        "model": meta.get("model"),
                        "ai_suggested_exercise_count": meta.get("ai_suggested_exercise_count"),
                        **_stop_columns,
                    },
                    # The database evaluates the deadline and claim fence. Python
                    # identity-map evaluation can compare SQLite-naive timestamps
                    # with aware UTC values and fail after the SQL update.
                    synchronize_session=False,
                )
            )
            if _n and evidence_ledger is not None:
                _insert_audit_row(self._db, evidence_ledger, job_id)
            if _n:
                _append_registry_gaps(self._db, job_id, meta.get("safety"))
                _add_event(
                    self._db,
                    job_id=job_id,
                    from_state="running",
                    to_state="succeeded",
                    event_type="result_persisted",
                    meta={
                        "worker_id": _me,
                        "verdict": str(verdict)[:32],
                        "notification_intent_version": 1,
                        "generation_completion": completion["state"],
                        # The persisted typed outcome: a saved technical-stop
                        # draft is `succeeded` but never completed.
                        "outcome": _outcome,
                    },
                )
                from app.services.generation_notifications import queue_completion_notices

                subject = (
                    self._db.query(PlanGenerationJob.doctor_id, PlanGenerationJob.patient_id)
                    .filter(
                        PlanGenerationJob.id == job_id,
                    )
                    .one()
                )
                queue_completion_notices(
                    self._db,
                    job_id=job_id,
                    doctor_id=subject.doctor_id,
                    patient_id=subject.patient_id,
                    result=result,
                    outcome=_outcome,
                    pushes=_pushes,
                )
            if _n:
                # Include notification staging in the same bound. Roll back
                # the entire success transaction if finalization overran.
                late = self._db.query(PlanGenerationJob.id).filter(
                    PlanGenerationJob.id == job_id, expired_predicate(self._db)).first()
                if late:
                    self._db.rollback()
                    _pushes.clear()
                    expire_due_jobs(self._db, job_id=job_id, statuses=("running",), guard=_fence)
                    self._db.commit()
                    return False
            else:
                expire_due_jobs(self._db, job_id=job_id, statuses=("running",), guard=_fence)
            self._db.commit()
            return bool(_n)

        # THE CALLER MUST KNOW WHETHER IT WON THE FENCE.
        #
        # This returned None whether the UPDATE matched one row or zero, so a
        # worker whose job had been cancelled, requeued or re-claimed by
        # another process still behaved as if it had persisted the plan: it
        # wrote a success usage row and fired the "plan awaiting approval"
        # notification, whose 24-hour dedup key then SUPPRESSED the real
        # owner's notification (audit H2). Returning the fence result makes the
        # loser silent by construction; the boolean is the invariant.
        attempts: list[int] = []

        def _counted_update() -> bool:
            attempts.append(1)
            return _update()

        try:
            _won = await self._terminal_write(_counted_update, label="mark_succeeded")
        except Exception as exc:
            # PostgreSQL's deferred guard rejects expiry between the last
            # application check and COMMIT. Only that named constraint is an
            # expiry; other database defects keep their original handling.
            original = getattr(exc, "orig", exc)
            diag = getattr(original, "diag", None)
            if getattr(diag, "constraint_name", None) != "ck_plan_job_submission_deadline":
                raise
            def _settle_expired_commit():
                self._db.rollback()
                _pushes.clear()
                expire_due_jobs(self._db, job_id=job_id, statuses=("running",), guard=_fence)
                self._db.commit()
            await db_in_thread(_settle_expired_commit)
            _won = False
        if not _won and len(attempts) > 1:
            # A RETRY THAT MATCHED NOTHING MAY FOLLOW OUR OWN LANDED COMMIT, one
            # whose answer the dropped connection lost. The row then reads
            # succeeded under this claim, and the plan, its events and notices
            # are ours: one read tells that from a displaced claim, so the
            # worker records its usage instead of calling itself fenced out.
            def _landed() -> bool:
                return (
                    self._db.query(PlanGenerationJob.id)
                    .filter(
                        PlanGenerationJob.id == job_id,
                        PlanGenerationJob.status == "succeeded",
                        *_fence,
                    )
                    .first()
                    is not None
                )

            _won = await db_in_thread_released(self._db, _landed)
        if not _won:
            logger.warning(
                "plan_job_success_write_fenced_out job_id=%s worker_id=%s "
                "(the row was not 'running' under this worker; no result was persisted)",
                job_id,
                _me,
            )
        elif _pushes:
            # E2-7: a tier-1 notice (plan_requires_review) is sent now, through
            # the sweeper's own claim/send/record path (SKIP LOCKED claim, so
            # the two never both send it). A failure here leaves the committed
            # row queued for the sweeper and never touches the plan.
            from app.services import notification_push_delivery

            try:
                await notification_push_delivery.deliver_prepared_pushes(
                    self._db.get_bind(), list(_pushes)
                )
            except Exception:  # noqa: BLE001 - delivery is after the commit
                logger.exception("plan_job_completion_push_deferred job_id=%s", job_id)
        return bool(_won)

    async def mark_failed(
        self,
        *,
        job_id: str,
        code: str,
        message: str,
        detail: str | None = None,
        failure_trace: dict[str, Any] | None = None,
        worker_id: str | None = None,
    ) -> bool:
        # Guard: only a 'running' job transitions to 'failed'. A cancelled job
        # whose worker then errors out must stay 'cancelled'. Plus §22.1
        # zombie fencing — same rationale as mark_succeeded.
        from app.features.plan_generation.jobs.identity import get_worker_id

        _me = worker_id or get_worker_id()
        _fence = claim_fence(job_id, _me)

        def _update() -> bool:
            _n = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.status == "running",
                    *_fence,
                )
                .update(
                    {
                        "status": "failed",
                        # progress_step is deliberately NOT overwritten. "status"
                        # already says the job failed; the step is the only record
                        # of WHERE it failed, and destroying it left the reviewing
                        # doctor with "generation stopped" and nothing else. The
                        # renderer names the stage from this field, and the
                        # resume path re-enters the pipeline at it.
                        "error_code": code[:80],
                        "error_message": (message or "")[:4000],
                        "error_detail": (detail or None) and detail[:2000],
                        "failure_trace_json": failure_trace,
                        # v7 section 20: "Retries must not hide reproducible
                        # defects." A provider timeout and a contraindication
                        # refusal both land here; without the class the episode
                        # cannot tell whether trying again is reasonable.
                        # Unknown codes stay NULL rather than being guessed.
                        "failure_class": generation_episode.class_for_code(code),
                        "completed_at": datetime.now(timezone.utc),
                    }
                )
            )
            if _n:
                _append_registry_gaps(self._db, job_id, failure_trace)
                _add_event(
                    self._db,
                    job_id=job_id,
                    from_state="running",
                    to_state="failed",
                    event_type="failed",
                    meta={"worker_id": _me, "error_code": str(code)[:64]},
                )
                from app.services.generation_notifications import queue_failure_notice

                queue_failure_notice(self._db, job_id=job_id)
            self._db.commit()
            return bool(_n)

        attempts: list[int] = []

        def _counted_update() -> bool:
            attempts.append(1)
            return _update()

        _won = await self._terminal_write(_counted_update, label="mark_failed")
        if not _won and len(attempts) > 1:
            # THE SAME LANDED-COMMIT QUESTION AS mark_succeeded (ledger OM-10).
            # A retry after a lost acknowledgement matches nothing because the
            # first commit already failed the row under this claim. Read as
            # "fenced out", the worker skipped the failure audit row and logged
            # a displacement that never happened. One read tells them apart:
            # the row is failed, with this code, under this claim.
            def _landed() -> bool:
                return (
                    self._db.query(PlanGenerationJob.id)
                    .filter(
                        PlanGenerationJob.id == job_id,
                        PlanGenerationJob.status == "failed",
                        PlanGenerationJob.error_code == code[:80],
                        *_fence,
                    )
                    .first()
                    is not None
                )

            _won = await db_in_thread_released(self._db, _landed)
        if not _won:
            logger.warning(
                "plan_job_failure_write_fenced_out job_id=%s worker_id=%s", job_id, _me
            )
        return bool(_won)

    async def fail_unclaimed(
        self, *, job_id: str, code: str, message: str, detail: str | None = None
    ) -> bool:
        """Fail a job that failed before any worker claimed it.

        A compare-and-swap on `queued`, like the claim itself: a claim or a
        cancel that got there first wins, and this writes nothing.
        """

        def _update() -> bool:
            _n = (
                self._db.query(PlanGenerationJob)
                .filter(PlanGenerationJob.id == job_id, PlanGenerationJob.status == "queued")
                .update(
                    {
                        "status": "failed",
                        "error_code": code[:80],
                        "error_message": (message or "")[:4000],
                        "error_detail": (detail or None) and detail[:2000],
                        # A retried job's earlier trace is not this failure's.
                        "failure_trace_json": None,
                        "failure_class": generation_episode.class_for_code(code),
                        "completed_at": datetime.now(timezone.utc),
                    },
                    synchronize_session=False,
                )
            )
            if _n:
                _add_event(
                    self._db,
                    job_id=job_id,
                    from_state="queued",
                    to_state="failed",
                    event_type="failed",
                    meta={"error_code": str(code)[:64]},
                )
                from app.services.generation_notifications import queue_failure_notice

                queue_failure_notice(self._db, job_id=job_id)
            self._db.commit()
            return bool(_n)

        try:
            return await db_in_thread(_update)
        except Exception:
            await db_in_thread(self._db.rollback)
            raise

    async def mark_needs_clinician_input(
        self,
        *,
        job_id: str,
        assessment: dict[str, Any],
        worker_id: str | None = None,
        self_report: dict[str, Any] | None = None,
    ) -> None:
        """Persist a non-plan context assessment as a terminal workflow state.

        Carries the same §22.1 zombie fence as mark_succeeded/mark_failed: a
        terminal write from a process that no longer owns the claim matches
        zero rows.

        `self_report` is what the run can state about itself without an
        outcome — the stage it reached, the stage timings, the attempt number.
        It goes to the same column the failure path uses. A clinical pause is a
        terminal state like any other, and until this parameter existed the
        report was written to a log line and the ROW said nothing: a held job,
        the one most in need of explanation, was the only ending that could not
        describe itself (staging job 861d026e, 2026-09-07).
        """
        from app.features.plan_generation.jobs.identity import get_worker_id

        _me = worker_id or get_worker_id()
        _fence = claim_fence(job_id, _me)

        def _update() -> None:
            _n = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.status == "running",
                    *_fence,
                )
                .update(
                    {
                        "status": "needs_clinician_input",
                        # Retain the persisted phase that actually stopped.
                        # A verification hold must not pretend Call1 stopped.
                        "result_json": assessment,
                        "verdict": "insufficient_information",
                        "escalation_level": result_escalation_level(assessment),
                        "media_registry_ids": bound_registry_ids(assessment),
                        "error_code": None,
                        "error_message": None,
                        "error_detail": None,
                        # A pause is not a failure — error_code stays null — but
                        # it still says what happened to the run.
                        "failure_trace_json": (
                            {"self_report": self_report} if self_report else None
                        ),
                        "completed_at": datetime.now(timezone.utc),
                    }
                )
            )
            if _n:
                _append_registry_gaps(self._db, job_id, assessment)
                _add_event(
                    self._db,
                    job_id=job_id,
                    from_state="running",
                    to_state="needs_clinician_input",
                    event_type="clinical_abstention",
                    meta={"worker_id": _me},
                )
            self._db.commit()

        await self._terminal_write(_update, label="mark_needs_clinician_input")

    async def record_usage(self, *, job_id: str, totals: dict[str, Any]) -> None:
        """Reconcile all durable physical attempts under the terminal owner fence.

        OS termination can skip an earlier worker's finally block. The durable
        call ledger survives and is summed once, rather than adding the resumed
        attempt to already-written success scalars or losing prior paid stages.
        """
        from app.features.plan_generation.jobs.identity import get_worker_id
        from app.features.plan_generation.infrastructure.usage_reconciliation import apply_job_usage_summary
        from app.models.plan_generation_call import PlanGenerationCall

        _me = get_worker_id()
        _fence = claim_fence(job_id, _me)

        def _update() -> None:
            terminal = (
                "succeeded",
                "needs_clinician_input",
                "failed",
                "cancelled",
                "approving",
                "rejected",
                "approved",
            )
            row = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.status.in_(terminal),
                    *_fence,
                )
                .with_for_update()
                .one_or_none()
            )
            if row is None:
                self._db.rollback()
                return
            columns = [
                getattr(PlanGenerationCall, name)
                for name in (
                    "id",
                    "attempt_no",
                    "stage",
                    "outcome",
                    "model",
                    "input_tokens",
                    "output_tokens",
                    "cached_tokens",
                    "reasoning_tokens",
                    "latency_ms",
                    "estimated_cost_usd",
                    "provider_observation_json",
                )
            ]
            calls = [
                dict(value._mapping)
                for value in self._db.query(*columns)
                .filter(
                    PlanGenerationCall.job_id == job_id,
                )
                .order_by(PlanGenerationCall.id)
                .all()
            ]
            # Canonical telemetry may have committed after a best-effort call
            # finalization failed. Use its exact physical identity for usage
            # only; never fabricate a completed clinical checkpoint/artifact.
            pending_ids = [call["id"] for call in calls if call["outcome"] == "pending"]
            if pending_ids:
                from app.models.llm_usage_log import LLMUsageLog

                known = {
                    item.physical_call_id: item
                    for item in self._db.query(LLMUsageLog)
                    .filter(
                        LLMUsageLog.job_id == job_id,
                        LLMUsageLog.clinic_id == row.clinic_id,
                        LLMUsageLog.physical_call_id.in_(pending_ids),
                        LLMUsageLog.outcome.is_not(None),
                        LLMUsageLog.outcome != "pending",
                    )
                    .all()
                }
                for call in calls:
                    item = known.get(call["id"])
                    if (
                        item is not None
                        and item.attempt_no == call["attempt_no"]
                        and item.stage == call["stage"]
                    ):
                        call.update(
                            outcome=item.outcome,
                            input_tokens=item.input_tokens,
                            output_tokens=item.output_tokens,
                            model=item.model,
                            latency_ms=item.latency_ms,
                            estimated_cost_usd=float(item.estimated_cost_usd)
                            if item.estimated_cost_usd is not None
                            else None,
                        )
            apply_job_usage_summary(row, calls, current=totals)
            self._db.commit()

        await db_in_thread(_update)

    async def requeue_at_budget_boundary(self, *, job_id: str) -> bool:
        """Continue this exact checkpointed job under a fresh bounded lease.

        Only the current running owner can hand off. Cooperative continuations
        have a separate finite budget from interrupted claims, and a 45-minute
        wall bound prevents continuous deferral. No episode, receipt or clinical
        snapshot is replaced and no stage result is discarded.
        """
        from app.features.plan_generation.jobs.identity import get_worker_id
        from app.features.plan_generation.jobs.recovery_budget import (
            MAX_BOUNDARY_CONTINUATIONS,
            MAX_BOUNDARY_JOB_SECONDS,
            boundary_count_expression,
            episode_started_at_expression,
            free_claims_expression,
        )

        me = get_worker_id()
        fence = claim_fence(job_id, me)

        def _update() -> bool:
            now = datetime.now(timezone.utc)
            if expire_due_jobs(self._db, job_id=job_id, statuses=("running",), guard=fence):
                self._db.commit()
                return False
            continuations = boundary_count_expression()
            changed = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.status == "running",
                    *fence,
                    PlanGenerationJob.attempt_count - free_claims_expression() < _STALE_MAX_CLAIMS,
                    continuations < MAX_BOUNDARY_CONTINUATIONS,
                    episode_started_at_expression()
                    >= now - timedelta(seconds=MAX_BOUNDARY_JOB_SECONDS),
                )
                .update(
                    {
                        "status": "queued",
                        "worker_id": None,
                        "heartbeat_at": None,
                        "completed_at": None,
                        "error_code": None,
                        "error_message": None,
                    },
                    synchronize_session=False,
                )
            )
            if changed:
                _add_event(
                    self._db,
                    job_id=job_id,
                    from_state="running",
                    to_state="queued",
                    event_type="continued_at_budget_boundary",
                )
            self._db.commit()
            return bool(changed)

        return await db_in_thread(_update)

    async def wait_for_ai_service(
        self, *, job_id: str, code: str, authority: dict | None = None
    ) -> bool:
        """Not terminal: this claim hands the job back to the queue, waiting
        for the AI service, instead of failing it (jobs/ai_service_wait; owner
        decisions D-1 and NEVER-FAIL-TRANSIENT). Fenced on this claim exactly
        like a terminal write; False when the row is no longer ours."""
        from app.features.plan_generation.jobs.ai_service_wait import move_to_waiting
        from app.features.plan_generation.jobs.identity import get_worker_id

        fence = claim_fence(job_id, get_worker_id())

        def _update() -> bool:
            try:
                return move_to_waiting(
                    self._db, job_id=job_id, code=code, guard=fence, authority=authority
                )
            except BaseException:
                self._db.rollback()
                raise

        return await db_in_thread(_update)

    async def cancel(self, *, job_id: str, doctor_id: int, clinic_id: int) -> bool:
        def _update() -> bool:
            updated = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.doctor_id == doctor_id,
                    PlanGenerationJob.clinic_id == clinic_id,
                    PlanGenerationJob.status.in_(["queued", "running"]),
                )
                .update(
                    {
                        "status": "cancelled",
                        "completed_at": datetime.now(timezone.utc),
                    }
                )
            )
            if updated:
                _add_event(
                    self._db,
                    job_id=job_id,
                    from_state="queued|running",
                    to_state="cancelled",
                    event_type="cancelled_by_doctor",
                )
                from app.services.generation_notifications import close_job_notices

                close_job_notices(self._db, job_id=job_id, doctor_id=doctor_id)
            self._db.commit()
            return updated > 0

        return await db_in_thread(_update)

    async def requeue_for_manual_retry(
        self, *, job_id: str, doctor_id: int, clinic_id: int, max_manual_retries: int
    ) -> str:
        """Put a retryable failed job back in the queue under the SAME id (C5).

        Returns "queued", "already_queued" or "already_running" (a re-click
        on a job already retrying), "not_found",
        "not_retryable", "superseded", "exhausted" or "in_flight". All but
        "not_found" are decided under the row lock. Layers before the one that
        decided the failure stay in
        the checkpoint and replay free; that layer and those after it are
        reset, and the reset recorded, so the retry dispatches fresh
        (candidate_checkpoint.reset_for_retry). A CONTRACT_CHANGED job has no
        entry valid under the new build: its whole checkpoint is discarded and
        every layer runs again. "in_flight": another generation holds the
        patient's (or this request's) in-flight slot, and its partial unique
        index refused the flip (C6).
        """
        from sqlalchemy.exc import IntegrityError

        from app.features.plan_generation.application.generation_condition import (
            CALL_FLOOR_KEY,
            LOGICAL_CALL_1,
            MANUAL_RETRY_EVENT,
        )
        from app.features.plan_generation.infrastructure.candidate_checkpoint import (
            CheckpointContractChanged,
            minimum_retry_calls,
            retry_fits_physical_budget,
            reset_for_retry,
        )
        from app.models.plan_generation_call import PlanGenerationCall
        from app.models.plan_generation_event import PlanGenerationEvent

        def _update() -> str:
            from .admission import require_capacity
            owner = (
                self._db.query(PlanGenerationJob.patient_id)
                .filter(PlanGenerationJob.id == job_id,
                        PlanGenerationJob.doctor_id == doctor_id,
                        PlanGenerationJob.clinic_id == clinic_id)
                .first()
            )
            if owner is None:
                self._db.rollback()
                return "not_found"
            if owner.patient_id is not None:
                generation_episode._lock_patient_for_episode(self._db, patient_id=owner.patient_id)
            row = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.doctor_id == doctor_id,
                    PlanGenerationJob.clinic_id == clinic_id,
                )
                .populate_existing()
                .with_for_update()
                .first()
            )
            if row is None:
                self._db.rollback()
                return "not_found"
            if deadline_for_row(row) <= datetime.now(timezone.utc):
                expire_due_jobs(self._db, job_id=job_id)
                self._db.commit()
                return "not_retryable"
            # A second click, or a re-click after a lost 202, is the same retry:
            # answer it, do not refuse it (A-DUR-6). Only a retry moves a job
            # out of `failed`, so a queued or running job that has one is
            # running that retry.
            if (
                row.status in ("queued", "running")
                and self._db.query(PlanGenerationEvent.id)
                .filter(
                    PlanGenerationEvent.job_id == job_id,
                    PlanGenerationEvent.event_type == MANUAL_RETRY_EVENT,
                )
                .first()
                is not None
            ):
                self._db.rollback()
                return f"already_{row.status}"
            from .unresolved_dispatch import UNRESOLVED_CODES, has_uncertain_checkpoint
            from .candidate_checkpoint import recoverable_pending_document
            retry_document = row.candidate_checkpoint_json
            pending_receipt = self._db.query(PlanGenerationCall.id).filter(
                PlanGenerationCall.job_id == job_id, PlanGenerationCall.outcome == "pending",
            ).first() is not None
            uncertain = row.status == "failed" and (
                pending_receipt
                or (row.error_code or "").strip().upper() in UNRESOLVED_CODES
                or has_uncertain_checkpoint(retry_document)
            )
            if uncertain:
                # Exact late receipts replay and dispatches proven never sent
                # are reset; a reserved call without its receipt keeps this job
                # refused for good. Its outcome is unknown, and this job never
                # sends it again (the patient's next intent is a new job).
                retry_document = recoverable_pending_document(self._db, row)
                if retry_document is None or pending_receipt:
                    self._db.rollback()
                    return "not_retryable"
                if row.patient_id is not None and self._db.query(PlanGenerationJob.id).filter(
                    PlanGenerationJob.clinic_id == row.clinic_id,
                    PlanGenerationJob.patient_id == row.patient_id,
                    PlanGenerationJob.id != row.id,
                    PlanGenerationJob.status.in_(generation_episode.ACTIVE_EPISODE_JOB_STATUSES),
                ).first() is not None:
                    self._db.rollback()
                    return "in_flight"
            # A confirmed late receipt permits recovery of this exact job only.
            if not uncertain and generation_episode.public_failure(row.status, row.error_code)[1] is not True:
                self._db.rollback()
                return "not_retryable"
            # A newer generation for the patient that did not fail supersedes
            # this one: replaying an old assessment beside a newer plan invites
            # approving the stale one.
            if (
                row.patient_id is not None
                and self._db.query(PlanGenerationJob.id)
                .filter(
                    PlanGenerationJob.clinic_id == row.clinic_id,
                    PlanGenerationJob.patient_id == row.patient_id,
                    PlanGenerationJob.id != row.id,
                    PlanGenerationJob.created_at > row.created_at,
                    PlanGenerationJob.status.notin_(("failed", "cancelled")),
                )
                .first()
                is not None
            ):
                self._db.rollback()
                return "superseded"
            used = int(
                self._db.query(func.count(PlanGenerationEvent.id))
                .filter(
                    PlanGenerationEvent.job_id == job_id,
                    PlanGenerationEvent.event_type == MANUAL_RETRY_EVENT,
                )
                .scalar()
                or 0
            )
            if used >= max_manual_retries:
                self._db.rollback()
                return "exhausted"
            # The same exclusive job lock fences paid reservations. Count every
            # attempt, including failed/unknown usage, before changing state or
            # checkpoints; an impossible retry must spend nothing.
            recorded = int(
                self._db.query(func.count(PlanGenerationCall.id))
                .filter(PlanGenerationCall.job_id == job_id)
                .scalar()
                or 0
            )
            # The completed receipt resolves a transport outcome, not a
            # rejection of the produced content. Preserve its completed
            # siblings even when the worker stored a generic failure code.
            retry_error_code = "CANDIDATE_DISPATCH_UNRESOLVED" if uncertain else row.error_code
            required = minimum_retry_calls(
                retry_document,
                error_code=retry_error_code,
                progress_step=row.progress_step,
            )
            if not retry_fits_physical_budget(required, recorded):
                self._db.rollback()
                return "exhausted"
            # Failed -> queued acquires a new place. Queued/running replay
            # returned above and never reserves twice. Refusal precedes all
            # checkpoint/event mutations and rolls the transaction back.
            require_capacity(self._db, clinic_id=clinic_id)
            # The append-only record of what the retry reset (C5): keys,
            # attempts and error types, never clinical text. The retry opens a
            # new C2 episode; its floor is the job's last call before it.
            floor = (
                self._db.query(func.max(PlanGenerationCall.id))
                .filter(PlanGenerationCall.job_id == job_id)
                .scalar()
            )
            meta: dict[str, Any] = {"retry": used + 1, CALL_FLOOR_KEY: int(floor or 0)}
            if uncertain:
                from .unresolved_dispatch import uncertain_entries

                unknown_before = len(uncertain_entries(row.candidate_checkpoint_json))
                never_sent = sum(
                    isinstance(value, dict) and value.get("not_dispatched") is True
                    for value in (retry_document.get("entries") or {}).values()
                )
                row.candidate_checkpoint_json = retry_document
                # A dispatch proven never sent is not a late receipt: it is
                # reset below (C5 branch a) and dispatched once.
                meta["late_receipts_reconciled"] = unknown_before == 0 or unknown_before > never_sent
                if never_sent:
                    meta["dispatches_never_sent"] = never_sent
            if not uncertain and row.error_code == CheckpointContractChanged.code:
                # Owner decision OM-5: every completed call is carried forward
                # under its own request hash; only what the new build asks
                # differently is bought (candidate_checkpoint).
                from .candidate_checkpoint import carry_forward_for_new_contract

                row.candidate_checkpoint_json, carried = carry_forward_for_new_contract(
                    row.candidate_checkpoint_json
                )
                meta["checkpoint_carried_forward"] = CheckpointContractChanged.code
                meta["carried_calls"] = len(carried)
                meta["reset_from"] = LOGICAL_CALL_1
            elif row.candidate_checkpoint_json is None:
                meta["reset_calls"], meta["reset_from"] = [], None
            else:
                # A new dict, not an in-place edit, so the encrypted column is
                # marked dirty. progress_step is still the failure's own here.
                row.candidate_checkpoint_json, meta["reset_calls"], meta["reset_from"] = (
                    reset_for_retry(
                        row.candidate_checkpoint_json,
                        error_code=retry_error_code,
                        progress_step=row.progress_step,
                    )
                )
            row.status = "queued"
            row.progress_step = "queued"
            row.worker_id = None
            row.heartbeat_at = None
            row.started_at = None
            row.completed_at = None
            row.error_code = None
            row.error_message = None
            row.error_detail = None
            row.failure_class = None
            _add_event(
                self._db,
                job_id=job_id,
                from_state="failed",
                to_state="queued",
                event_type=MANUAL_RETRY_EVENT,
                meta=meta,
            )
            try:
                self._db.commit()
            except IntegrityError:
                self._db.rollback()
                return "in_flight"
            return "queued"

        try:
            return await db_in_thread(_update)
        except BaseException:
            await db_in_thread(self._db.rollback)
            raise

    async def claim_for_approval(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        expected_edit_count: int | None = None,
    ) -> bool:
        def _update() -> bool:
            owner = (
                self._db.query(PlanGenerationJob.patient_id, PlanGenerationJob.episode_id)
                .filter(PlanGenerationJob.id == job_id,
                        PlanGenerationJob.doctor_id == doctor_id,
                        PlanGenerationJob.clinic_id == clinic_id)
                .first()
            )
            if owner is None:
                return False
            if owner.patient_id is not None:
                # Share the admission lock with open_or_join: a refreshed
                # episode cannot supersede this one between review and claim.
                generation_episode._lock_patient_for_episode(self._db, patient_id=owner.patient_id)
            # THE CLAIM BINDS THE REVISION. The use case compares edit_count on
            # a snapshot; an edit committed between that read and this UPDATE
            # would otherwise be approved unseen (Astra probe 2026-09-05:
            # reviewed reps 12, edit to reps 30 landed, approval wrote reps 12
            # while the job held 30). The revision predicate lives in the same
            # guarded UPDATE as the status predicate, so it cannot be raced.
            conditions = [
                PlanGenerationJob.id == job_id,
                PlanGenerationJob.doctor_id == doctor_id,
                PlanGenerationJob.clinic_id == clinic_id,
                PlanGenerationJob.status == "succeeded",
                # Historical jobs without an episode retain their existing
                # contract. An episode is approvable while it still answers
                # the patient's question: open, or superseded only by newer
                # episodes that produced nothing (C7-1). Read under the
                # patient's admission lock taken above.
                or_(
                    PlanGenerationJob.episode_id.is_(None),
                    _episode_still_answers_the_question(),
                ),
            ]
            if expected_edit_count is not None:
                conditions.append(
                    func.coalesce(PlanGenerationJob.edit_count, 0) == int(expected_edit_count)
                )
            # `approving` is an active status (HX D c2/d1, v1170): it holds the
            # patient and the request like queued|running, and the database's
            # partial UNIQUE indexes say so. A claim while another active job
            # holds either is refused here, under the patient lock taken above,
            # instead of colliding with the index.
            other = aliased(PlanGenerationJob)
            conditions.append(
                ~exists().where(
                    other.id != PlanGenerationJob.id,
                    other.clinic_id == PlanGenerationJob.clinic_id,
                    other.status.in_(ACTIVE_JOB_STATUSES),
                    or_(
                        and_(
                            PlanGenerationJob.patient_id.is_not(None),
                            other.patient_id == PlanGenerationJob.patient_id,
                        ),
                        and_(
                            other.doctor_id == PlanGenerationJob.doctor_id,
                            other.request_hash == PlanGenerationJob.request_hash,
                        ),
                    ),
                ).correlate(PlanGenerationJob)
            )
            updated = (
                self._db.query(PlanGenerationJob)
                .filter(*conditions)
                .update({"status": "approving"}, synchronize_session=False)
            )
            if updated:
                _add_event(
                    self._db,
                    job_id=job_id,
                    from_state="succeeded",
                    to_state="approving",
                    event_type="approval_claimed",
                )
            self._finish_approval_write()
            return updated > 0

        return await db_in_thread(_update)

    async def release_approval_claim(self, *, job_id: str, doctor_id: int, clinic_id: int) -> None:
        def _update() -> None:
            _n = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.doctor_id == doctor_id,
                    PlanGenerationJob.clinic_id == clinic_id,
                    PlanGenerationJob.status == "approving",
                )
                .update({"status": "succeeded"})
            )
            if _n:
                _add_event(
                    self._db,
                    job_id=job_id,
                    from_state="approving",
                    to_state="succeeded",
                    event_type="approval_released",
                )
            self._finish_approval_write()

        await db_in_thread(_update)

    async def mark_approved(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        plan_id: int,
    ) -> None:
        def _update() -> int:
            return apply_approval(
                self._db,
                job_id=job_id,
                doctor_id=doctor_id,
                clinic_id=clinic_id,
                plan_id=plan_id,
                commit_on_write=self._commit_on_write,
            )

        if not await db_in_thread(_update):
            from app.features.plan_generation.domain import JobNotApprovable
            from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal

            # The composite approval transaction rolls back in the route, so
            # the plan written a moment ago is not left without its job.
            raise JobNotApprovable(
                "The approval claim on this job was lost before the plan was "
                "recorded. Reload and review the current plan.",
                reason=ApprovalRefusal.APPROVAL_CLAIM_LOST,
            )

    async def mark_rejected(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        rejection_reason: str | None,
    ) -> None:
        def _update() -> bool:
            _n = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.doctor_id == doctor_id,
                    PlanGenerationJob.clinic_id == clinic_id,
                    # RejectPlanUseCase checks this on a snapshot; this makes it
                    # true at write time, so a reject cannot land on an
                    # approval that won the race (review F5).
                    PlanGenerationJob.status.in_(("succeeded", "running")),
                )
                .update(
                    {
                        "status": "rejected",
                        "rejected_at": datetime.now(timezone.utc),
                        "rejection_reason": (rejection_reason or "")[:500] or None,
                    }
                )
            )
            if _n:
                _add_event(
                    self._db,
                    job_id=job_id,
                    from_state="succeeded|running",
                    to_state="rejected",
                    event_type="rejected_by_doctor",
                )
                from app.services.generation_notifications import close_job_notices

                close_job_notices(self._db, job_id=job_id, doctor_id=doctor_id)
            self._finish_approval_write()
            return bool(_n)

        if not await db_in_thread(_update):
            from app.features.plan_generation.domain import JobNotApprovable
            from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal

            # The precondition RejectPlanUseCase checked on its snapshot, lost
            # to a concurrent decision between that read and this write.
            raise JobNotApprovable(
                "This job is no longer awaiting review; it cannot be rejected.",
                reason=ApprovalRefusal.WRONG_STATE,
            )

    async def get_original_result(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
    ) -> dict[str, Any] | None:
        """The preserved pre-edit plan, or None if the job was never edited.

        Scoped to the owning doctor and clinic like every other read here, so a
        preserved plan is no more reachable across a tenancy boundary than the
        live one.
        """

        def _read() -> dict[str, Any] | None:
            row = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.doctor_id == doctor_id,
                    PlanGenerationJob.clinic_id == clinic_id,
                )
                .first()
            )
            if row is None:
                return None
            value = row.original_result_json
            return value if isinstance(value, dict) else None

        return await db_in_thread(_read)

    async def update_result(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        result: dict[str, Any],
        expected_edit_count: int | None = None,
        counts_as_edit: bool = True,
    ) -> int:
        """Replace the stored result; return the resulting revision.

        `counts_as_edit=False` writes the row WITHOUT moving the revision. Its
        only caller is the approval recording the doctor's own review decisions
        into the plan they just reviewed: the dispositions and media answers are
        the record OF that review, not a change TO the reviewed document.
        Counting them made `activated_edit_count` exceed `reviewed_edit_count`
        on every honest approval (staging job 993cb5ea, 2026-09-07), so the
        receipt reported a late edit on plans nobody had edited.
        """

        def _update() -> int:
            row = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == job_id,
                    PlanGenerationJob.doctor_id == doctor_id,
                    PlanGenerationJob.clinic_id == clinic_id,
                )
                .populate_existing()
                .with_for_update()
                .first()
            )
            if row is None:
                return -1
            if row.status not in {"succeeded", "approving"}:
                # Even an older client without a revision cannot overwrite a
                # completed approval after waiting for its transaction lock.
                return -2
            # Compare-and-set on the revision, under the row lock: -2 says the
            # revision moved and nothing was written.
            if expected_edit_count is not None and (
                row.status != "succeeded" or int(row.edit_count or 0) != expected_edit_count
            ):
                # An editor may have read succeeded before waiting for an
                # activation lock. Re-check lifecycle on the locked fresh row.
                return -2
            if counts_as_edit and row.episode_id is not None and (
                self._db.query(PlanGenerationJob.id)
                .filter(PlanGenerationJob.id == job_id, _episode_still_answers_the_question())
                .first()
                is None
            ):
                # A doctor's edit of a plan whose episode no longer answers the
                # question, re-checked under the row lock (register E4-6). The
                # approval's own review record (counts_as_edit=False) runs
                # inside a claim that already verified it.
                return -3
            # First edit only. Later edits must not overwrite this, or it stops
            # being the generated draft and becomes merely the previous
            # revision — a different and much less useful record.
            if row.original_result_json is None:
                row.original_result_json = row.result_json
            previous_media = ((row.result_json or {}).get("__meta") or {}).get("confirmed_media") or {}
            from app.features.plan_generation.application.generation_completion import (
                record_generation_completion, completion_progress_step,
            )
            completion = record_generation_completion(result)
            row.progress_step = completion_progress_step(row.progress_step, row.status, completion)
            row.result_json = result
            row.escalation_level = result_escalation_level(result)
            row.media_registry_ids = bound_registry_ids(result)
            if isinstance(result, dict) and result.get("verdict"):
                # The queue reads the plain verdict as it read the result's.
                row.verdict = str(result["verdict"])[:40]
            if counts_as_edit:
                row.edit_count = (row.edit_count or 0) + 1
            if previous_media:
                # Collect removed unpublished bytes in this same edit transaction,
                # while retaining current, pending re-preview and published media.
                from app.features.plan_generation.infrastructure.media_service import cleanup_unused_media
                cleanup_unused_media(self._db, row)
            self._finish_approval_write()
            return int(row.edit_count or 0)

        return await db_in_thread(_update)


_PRE_TERMINAL = ("queued", "running")


def result_escalation_level(result: Any) -> str | None:
    """The escalation level a result states, as the queue shows it (HX L-36)."""
    if not isinstance(result, dict):
        return None
    meta = result.get("__meta") if isinstance(result.get("__meta"), dict) else {}
    value = result.get("escalation_level") or meta.get("escalation_level")
    return str(value)[:16] if value else None


def _liveness(row: PlanGenerationJob) -> tuple[str, float | None]:
    """State the job's actual condition, on every read.

    Returns (liveness, heartbeat_age_seconds).

      terminal — reached a final state; liveness is not a question
      live     — owned, and its worker beat within HEARTBEAT_STALE_SECONDS
      stuck    — pre-terminal but unowned or gone silent: NOTHING IS RUNNING IT

    "stuck" is the value that used to be undetectable. A dead job and a job
    mid-generation both read as `running`, so the only way to tell them apart was
    to wait for a timeout that never came. Now every status read answers it, and
    callers (and probes) can assert instead of guess.
    """
    return liveness_of(row.status, row.worker_id, row.heartbeat_at)


def liveness_of(status, worker_id, heartbeat_at) -> tuple[str, float | None]:
    """`_liveness` over the three plain columns it reads (the poll's ETag uses it too)."""
    from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS

    if status not in _PRE_TERMINAL:
        return "terminal", None

    beat = heartbeat_at
    if beat is None:
        return "stuck", None
    if beat.tzinfo is None:
        beat = beat.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - beat).total_seconds()
    if not worker_id or age > HEARTBEAT_STALE_SECONDS:
        return "stuck", age
    return "live", age


def _to_record(
    row: PlanGenerationJob,
    *,
    manual_retries_used: int = 0,
    call_floor: int | None = None,
    physical_calls_recorded: int = 0,
    episode_status: str | None = None,
    recovery_document: dict | None = None,
    historically_settled: bool = False,
    dispatch_disposition: Any = None,
) -> JobRecord:
    from app.features.plan_generation.infrastructure.candidate_checkpoint import minimum_retry_calls
    from .unresolved_dispatch import UNRESOLVED_CODES, has_uncertain_checkpoint

    from app.features.plan_generation.application.dispatch_recovery_condition import dispatch_recovery_condition

    liveness, beat_age = _liveness(row)
    now = datetime.now(timezone.utc)
    in_flight_until = dispatch_disposition.in_flight_until if dispatch_disposition else None
    # Resolved once at submission and stored with the job, so it is available
    # from the first poll rather than only after the plan exists.
    payload = row.request_payload if isinstance(row.request_payload, dict) else {}
    output_language = payload.get("output_language") or None
    return JobRecord(
        job_id=row.id,
        status=row.status,
        # The persisted typed outcome (v1218), never re-derived on read.
        outcome=getattr(row, "outcome", None),
        generation_strategy=getattr(row, "generation_strategy", None),
        episode_status=episode_status,
        progress_step=row.progress_step or "",
        result=row.result_json if isinstance(row.result_json, dict) else None,
        error_code=row.error_code,
        error_message=row.error_message,
        error_detail=row.error_detail,
        # WHICH KIND of stop this was. Already computed and stored on every
        # failure (`mark_failed` -> generation_episode.class_for_code), and
        # until now never leaving the database: `failure_class` appeared zero
        # times in the API schema and routes.
        #
        # The cost of that is not cosmetic. A LATERALITY_MISMATCH is a
        # wrong-side never-event, classified `clinical`, and the doctor was
        # shown the same red "stopped before a plan was written" pill as an
        # UNEXPECTED_ERROR crash -- beside a retry affordance. Retrying a
        # laterality contradiction is exactly the wrong action.
        failure_class=row.failure_class,
        created_at=row.created_at.isoformat() if row.created_at else "",
        generation_deadline_at=deadline_for_row(row).isoformat(),
        started_at=row.started_at.isoformat() if row.started_at else None,
        completed_at=row.completed_at.isoformat() if row.completed_at else None,
        updated_at=getattr(row, "updated_at", None),
        liveness=liveness,
        worker_id=row.worker_id,
        heartbeat_age_seconds=round(beat_age, 1) if beat_age is not None else None,
        attempt_count=row.attempt_count or 0,
        stage_usage=(row.stage_usage_json or None),
        usage_totals={
            "input_tokens": getattr(row, "input_tokens", None),
            "output_tokens": getattr(row, "output_tokens", None),
            "cache_read_tokens": getattr(row, "cache_read_tokens", None),
            "estimated_cost_usd": getattr(row, "estimated_cost_usd", None),
            "model_route": getattr(row, "model", None),
        },
        output_language=output_language,
        edit_count=row.edit_count or 0,
        # Reported as a boolean, not as the document: the review screen needs to
        # know an original EXISTS to offer it, and shipping a second full plan
        # on every status poll would double the payload of a screen that polls
        # every two seconds.
        has_original_result=row.original_result_json is not None,
        patient_id=getattr(row, "patient_id", None),
        # The run's own account of itself, out of the column the failure and
        # clinical-pause paths write. It was stored and never read: an ending
        # without a plan could describe itself only to a database session.
        # `getattr`, for the same reason `patient_id` above uses it: a row
        # selected without this column must not turn every job detail read into
        # a 500, which is exactly what happened on 2026-09-05 for 24 minutes.
        # Only on the ending that wrote it: the column outlives a retry as
        # forensic data, and the failed attempt's account does not describe a
        # retried, running or later successful job.
        self_report=(
            (getattr(row, "failure_trace_json", None) or {}).get("self_report")
            if isinstance(getattr(row, "failure_trace_json", None), dict)
            and row.status in ("failed", "needs_clinician_input")
            else None
        ),
        manual_retries_used=manual_retries_used,
        call_floor=call_floor,
        dispatch_recovery=dispatch_recovery_condition(
            checkpoint=getattr(row, "candidate_checkpoint_json", None), status=row.status,
            error_code=row.error_code, reconciled=recovery_document is not None,
            historically_settled=historically_settled,
            abandoned=bool(dispatch_disposition and dispatch_disposition.abandoned(now)),
            not_dispatched=bool(dispatch_disposition and dispatch_disposition.not_dispatched()),
            in_flight_until=in_flight_until.isoformat() if in_flight_until else None,
            # As generation_condition counts them: a reserved call with no
            # recorded outcome is uncertain whatever the checkpoint says.
            pending_receipts=(
                sum(call.outcome == "pending" for call in dispatch_disposition.possibly_billed)
                if dispatch_disposition
                else None
            ),
        ),
        retry_confirmed_after_uncertainty=recovery_document is not None,
        retry_blocked_by_uncertainty=(row.status == "failed" and recovery_document is None and (
            (row.error_code or "").strip().upper() in UNRESOLVED_CODES
            or has_uncertain_checkpoint(getattr(row, "candidate_checkpoint_json", None))
        )),
        retry_minimum_calls=minimum_retry_calls(
            recovery_document if recovery_document is not None else getattr(row, "candidate_checkpoint_json", None),
            error_code="CANDIDATE_DISPATCH_UNRESOLVED" if recovery_document is not None else row.error_code,
            progress_step=row.progress_step,
        )
        if row.status == "failed"
        else 0,
        physical_calls_recorded=physical_calls_recorded,
    )
