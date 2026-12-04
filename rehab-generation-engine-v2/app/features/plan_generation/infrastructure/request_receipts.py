"""Atomic job/episode/intent creation, with durable replay before chart capture."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from sqlalchemy import or_, text
from sqlalchemy.exc import IntegrityError

from app.core.db_thread import db_in_thread
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_request_receipt import PlanGenerationRequestReceipt
from app.services.generation_episode import ACTIVE_EPISODE_JOB_STATUSES, GenerationEpisodeInFlight
from .job_repo import SqlJobRepo
from .unresolved_dispatch import HeldPatient, unresolved_patient_job, unresolved_request_job


class SubmissionIntentConflict(ValueError):
    """An existing explicit intent cannot silently become another generation."""


class InvalidSubmissionKey(ValueError):
    """An opaque transport key exceeded the bounded storage contract."""


class PatientGenerationInFlight(ValueError):
    """Another doctor's generation or approval for this patient is in progress."""


class DispatchUnresolved(ValueError):
    """This doctor's ended generation for the patient still has provider work
    that may be in flight, or an answer awaiting its Retry. An ended job is
    never joined (C6 joins executing work) and never resumed by a new intent."""

    code = "CANDIDATE_DISPATCH_UNRESOLVED"

    def __init__(self, message: str, *, job_id: str | None = None, in_flight_until=None):
        super().__init__(message)
        self.job_id = job_id
        self.in_flight_until = in_flight_until


class CancelledDispatchUnresolved(DispatchUnresolved):
    """Cancellation cannot settle an unknown provider request."""


def _dispatch_unresolved(held) -> DispatchUnresolved:
    kind = CancelledDispatchUnresolved if held[1] == "cancelled" else DispatchUnresolved
    until = getattr(held, "in_flight_until", None)
    if until is None:
        message = (
            "The patient's previous generation has a confirmed provider answer that is not "
            "reconciled. Retry that generation, or have an operator settle it, before "
            "starting another. It will not be resumed by a new generation."
        )
    else:
        message = (
            "The patient's previous generation has a provider request that may still be in "
            "flight. It will not be resumed or delivered. A new generation can start after "
            f"{until.isoformat(timespec='seconds')}, when that request can no longer be in flight."
        )
    return kind(message, job_id=str(held[0]), in_flight_until=until)


@dataclass(frozen=True)
class EnqueuedSubmission:
    job_id: str
    created: bool
    payload: dict[str, Any] | None = None
    status: str = "queued"
    joined: bool = False
    # Answered by the plan an identical earlier request produced (C-C4).
    reused: bool = False
    # A receipt read: the documents the original (creating) answer named as not
    # attached. A fresh submission names them from `payload` instead.
    documents_not_attached: tuple[int, ...] = ()


def key_digest(value: str | None) -> str | None:
    if value is None:
        return None
    if not value.strip() or len(value.encode("utf-8")) > 256 or any(ord(c) < 32 for c in value):
        raise InvalidSubmissionKey(
            "Idempotency-Key must be a nonempty opaque value of at most 256 UTF-8 bytes."
        )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _lock(db: Any, *, kind: str, doctor_id: int, clinic_id: int, identity: str) -> None:
    if db.get_bind().dialect.name != "postgresql":
        return
    value = f"plan-generation:{kind}:{clinic_id}:{doctor_id}:{identity}"
    lock_id = int.from_bytes(hashlib.sha256(value.encode()).digest()[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:identity)"), {"identity": lock_id})


def _receipt(
    db: Any, *, doctor_id: int, clinic_id: int, digest: str, client_request_hash: str
) -> tuple[str, str, bool, bool] | None:
    row = (
        db.query(PlanGenerationRequestReceipt)
        .filter_by(
            doctor_id=doctor_id,
            clinic_id=clinic_id,
            key_sha256=digest,
        )
        .first()
    )
    if row is None:
        return None
    if row.client_request_hash != client_request_hash:
        raise SubmissionIntentConflict(
            "This submission key already belongs to different submitted content. Start a new submission intent."
        )
    # A durable receipt is not an authorization token. The caller checks the
    # current assignment before here; recheck the job's scope before returning.
    job = (
        db.query(PlanGenerationJob.id, PlanGenerationJob.status, PlanGenerationJob.request_hash)
        .filter_by(
            id=row.job_id,
            doctor_id=doctor_id,
            clinic_id=clinic_id,
            patient_id=row.patient_id,
        )
        .first()
    )
    if job is None:
        raise SubmissionIntentConflict(
            "The original submission is no longer available in this scope."
        )
    # A receipt that names another request's job was answered by a join (C6),
    # one marked reused by the plan of an identical request (C-C4); its replay
    # answers the same way.
    joined, reused = _receipt_answer(row.request_hash, job[2])
    return str(job[0]), str(job[1]), joined, reused


# What a receipt records as the request hash of a join decided before the
# request was prepared (RC-7): there is no prepared request, and a value that
# differs from the joined job's own hash is exactly what marks a join on replay.
_JOINED_BEFORE_PREPARATION = "joined-before-preparation"
# What a receipt records as the request hash when the request was answered by
# the plan an identical earlier request produced (C-C4). The reused job's own
# hash is the same as this request's, so storing it made the receipt
# indistinguishable from one whose key created the job, and a lost `reused`
# answer was recovered as a replay (v2-api-contract gap 1).
_REUSED_PLAN_FROM_SAME_INPUT = "reused-plan-from-same-input"


def _receipt_answer(receipt_request_hash: str | None, job_request_hash: str | None) -> tuple[bool, bool]:
    """(joined, reused) of the answer a receipt recorded, for its replay and its read."""
    if receipt_request_hash == _REUSED_PLAN_FROM_SAME_INPUT:
        return False, True
    return receipt_request_hash != job_request_hash, False


def _join_or_refuse(in_flight: HeldPatient, *, doctor_id: int) -> tuple[tuple[str, str], bool]:
    """((job_id, status), colleague_joined) for a joinable generation; raises otherwise."""
    if in_flight[2] != int(doctor_id) and in_flight[1] not in JOINABLE_BY_COLLEAGUE:
        # A colleague joins a GENERATION that is running (C6, owner decision
        # RC-6). An approval in progress or an ended job with unresolved
        # provider work is the creating doctor's alone to resolve.
        raise PatientGenerationInFlight(
            "A generation for this patient is already in progress for another doctor."
        )
    if in_flight[1] not in ACTIVE_EPISODE_JOB_STATUSES:
        # Joining an ended job answered a new intent with a dead one (audit C,
        # C8). It holds the patient until its request can no longer be in
        # flight; then a new intent is admitted as a fresh job.
        raise _dispatch_unresolved(in_flight)
    return (str(in_flight[0]), str(in_flight[1])), in_flight[2] != int(doctor_id)


# The statuses of a job whose generation produced a plan the doctor can open.
# An identical Generate is answered by it, not by another paid run (decision
# HX C-C4, D-16, A F8#12); a rejected plan is not offered back.
REUSABLE_PLAN_STATUSES = ("succeeded", "approving", "approved")
# A TECHNICAL STOP IS NOT THE INPUT'S ANSWER (ROOT-LEDGER S2): status alone answered
# an identical Generate with a saved technical stop, so the doctor's request got the
# stop back instead of a run. Every other settled outcome IS that input's plan and is
# returned (HX C-C4; a new paid run is the doctor's explicit Regenerate). 79d4fce
# reused only `completed_four_language`, which staging never reached (0/4 jobs), so
# every identical submit there would have bought a second generation.
from app.features.plan_generation.application.generation_outcome import STOPPED_TECHNICAL as UNREUSABLE_PLAN_OUTCOME  # noqa: E402


def _plan_from_same_input(
    db: Any, *, doctor_id: int, clinic_id: int, patient_id: Any, request_hash: str
) -> tuple[str, str] | None:
    """The newest job of this doctor whose plan came from exactly this input, built by today's engine."""
    if patient_id is None:
        return None
    row = (
        db.query(PlanGenerationJob.id, PlanGenerationJob.status, PlanGenerationJob.result_json)
        .filter(
            PlanGenerationJob.doctor_id == doctor_id,
            PlanGenerationJob.clinic_id == clinic_id,
            PlanGenerationJob.patient_id == int(patient_id),
            PlanGenerationJob.request_hash == request_hash,
            PlanGenerationJob.status.in_(REUSABLE_PLAN_STATUSES),
            or_(PlanGenerationJob.outcome.is_(None), PlanGenerationJob.outcome != UNREUSABLE_PLAN_OUTCOME),
        )
        .order_by(PlanGenerationJob.created_at.desc())
        .first()
    )
    if row is None or not _built_by_todays_engine(db, row[2]):
        return None
    return str(row[0]), str(row[1])


def _built_by_todays_engine(db: Any, result_json: Any) -> bool:
    """Whether a stored plan is what this build would produce from the same input.

    The request hash names the doctor's input, the chart snapshot and the policy, but not the engine that
    turned them into a plan. Without this check an identical Generate after an engine release (a new call
    contract) or after a registry correction (a bound exercise's text, instructions or video changed or the
    row was retired) was answered with the plan built from the superseded parts. A stored plan is reused only
    when its artifact names today's CONTRACT_VERSION and every registry row it bound still has the content
    hash it was bound with; anything else — including an artifact that does not record these — is a new run.
    """
    from app.features.plan_generation.engine_identity import CONTRACT_VERSION

    meta = result_json.get("__meta") if isinstance(result_json, dict) else None
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    if not isinstance(artifact, dict) or artifact.get("contract_version") != CONTRACT_VERSION:
        return False
    # A manually maintained version cannot identify changed prompts or schemas.
    # Reuse requires the same executable contract that protects checkpoints;
    # legacy artifacts without that proof remain readable but are not reused.
    from app.features.plan_generation.infrastructure.candidate_checkpoint import candidate_contract_hash

    if artifact.get("candidate_contract_hash") != candidate_contract_hash():
        return False
    safety = meta.get("safety") if isinstance(meta, dict) else None
    bound = {
        str(binding["registry_id"]): binding.get("registry_content_sha256")
        for binding in ((safety or {}).get("media_bindings") or [])
        if isinstance(binding, dict) and binding.get("registry_id")
    }
    if not bound:
        return True
    current = _current_registry_hashes(db, list(bound))
    return all(sha is not None and current.get(registry_id) == sha for registry_id, sha in bound.items())


def _current_registry_hashes(db: Any, registry_ids: list[str]) -> dict[str, str | None]:
    """Content hash of each ACTIVE registry row, by the engine's own definition (exercise_repo)."""
    from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
    from app.models.exercise_library import ExerciseLibrary

    rows = (
        db.query(ExerciseLibrary)
        .filter(ExerciseLibrary.exercise_id.in_(registry_ids), ExerciseLibrary.is_active.is_(True))
        .all()
    )
    return {row.exercise_id: _row_to_registry(row).registry_content_sha256 for row in rows}


def _patient_in_flight(db: Any, *, clinic_id: int, patient_id: Any) -> HeldPatient | None:
    """The generation that holds this patient in this clinic (C6), if any:
    (job_id, status, doctor_id), with its `in_flight_until`.

    An active generation or approval; else an ended one whose provider work
    may still be in flight (unresolved_dispatch). Read under the patient's
    episode lock, the same lock open_or_join takes next (advisory transaction
    locks are re-entrant within a session), so a concurrent submitter sees the
    winner's committed job instead of colliding on the unique index.
    """
    if patient_id is None:
        return None
    from app.services.generation_episode import _lock_patient_for_episode

    _lock_patient_for_episode(db, patient_id=int(patient_id))
    row = (
        db.query(PlanGenerationJob.id, PlanGenerationJob.status, PlanGenerationJob.doctor_id)
        .filter(
            PlanGenerationJob.clinic_id == clinic_id,
            PlanGenerationJob.patient_id == int(patient_id),
            PlanGenerationJob.status.in_(ACTIVE_EPISODE_JOB_STATUSES),
        )
        .first()
    )
    if row is not None:
        return HeldPatient(str(row[0]), str(row[1]), int(row[2]))
    held = unresolved_patient_job(db, patient_id=int(patient_id), clinic_id=clinic_id)
    if held is None:
        return None
    return HeldPatient(str(held[0]), str(held[1]), int(held[2]), held.in_flight_until)


def read_submission_receipt(
    db: Any, *, doctor_id: int, clinic_id: int, patient_id: int, idempotency_key: str
) -> EnqueuedSubmission | None:
    """Read a committed receipt without capturing a chart or scheduling work.

    Current patient access must be checked by the caller. Both sides of the
    join are scoped so an inconsistent receipt cannot disclose another job.
    """
    digest = key_digest(idempotency_key)
    row = (
        db.query(
            PlanGenerationJob.id,
            PlanGenerationJob.status,
            PlanGenerationJob.request_hash,
            PlanGenerationRequestReceipt.request_hash,
            PlanGenerationJob.request_payload,
        )
        .join(
            PlanGenerationRequestReceipt,
            PlanGenerationRequestReceipt.job_id == PlanGenerationJob.id,
        )
        .filter(
            PlanGenerationRequestReceipt.key_sha256 == digest,
            PlanGenerationRequestReceipt.doctor_id == doctor_id,
            PlanGenerationRequestReceipt.clinic_id == clinic_id,
            PlanGenerationRequestReceipt.patient_id == patient_id,
            PlanGenerationJob.doctor_id == doctor_id,
            PlanGenerationJob.clinic_id == clinic_id,
            PlanGenerationJob.patient_id == patient_id,
        )
        .first()
    )
    if row is None:
        return None
    # Joined and reused exactly as _receipt answers the POST replay (C6, C-C4).
    joined, reused = _receipt_answer(row[3], row[2])
    # The original answer of a job this key created named the documents it
    # could not attach (routes.enqueue_plan_job); a join or reuse named none.
    payload = row[4] if isinstance(row[4], dict) and not joined and not reused else {}
    return EnqueuedSubmission(
        str(row[0]),
        False,
        status=str(row[1]),
        joined=joined,
        reused=reused,
        documents_not_attached=tuple(int(d) for d in payload.get("documents_not_attached") or ()),
    )


# A second doctor's Generate for a patient whose generation is RUNNING joins it
# (program C6, owner decision RC-6, 2026-10-04). It was refused 409 because job
# routes are scoped to the creating doctor; the join now records a durable,
# per-job read grant for the joining doctor (an event on the job's own ledger).
# The clinic and patient-assignment checks of every route are unchanged.
JOINABLE_BY_COLLEAGUE = ("queued", "running")
COLLEAGUE_JOINED_EVENT = "joined_by_colleague"


def record_colleague_join(db: Any, *, job_id: str, doctor_id: int, status: str) -> None:
    from app.models.plan_generation_event import PlanGenerationEvent

    if colleague_has_joined(db, job_id=job_id, doctor_id=doctor_id):
        return
    db.add(
        PlanGenerationEvent(
            job_id=job_id,
            from_state=status,
            to_state=status,
            event_type=COLLEAGUE_JOINED_EVENT,
            meta={"doctor_id": int(doctor_id)},
        )
    )


def colleague_has_joined(db: Any, *, job_id: str, doctor_id: int) -> bool:
    """Whether `doctor_id` joined `job_id` as a colleague (see above)."""
    from app.models.plan_generation_event import PlanGenerationEvent

    rows = (
        db.query(PlanGenerationEvent.meta)
        .filter(
            PlanGenerationEvent.job_id == job_id,
            PlanGenerationEvent.event_type == COLLEAGUE_JOINED_EVENT,
        )
        .all()
    )
    return any((meta or {}).get("doctor_id") == int(doctor_id) for (meta,) in rows)


async def enqueue_submission(
    db: Any,
    *,
    doctor_id: int,
    clinic_id: int,
    idempotency_key: str | None,
    client_request_hash: str,
    prepare_payload: Callable[[], Awaitable[tuple[dict[str, Any], str]]],
    patient_id: int | None = None,
    regenerate: bool = False,
) -> EnqueuedSubmission:
    """Replay one intent forever; join the patient's running generation; answer
    identical input with its plan; refresh fresh intents.

    Lock order is intent, patient episode, semantic payload, admission mutex. No
    lock spans a provider call. Job, episode, and receipt commit together before
    scheduling. prepare_payload (the Patient360 capture) runs only when no
    generation of this patient can answer the request (RC-7): a join is decided
    from the patient first. An identical request whose plan succeeded is
    answered by that plan unless the doctor asked to `regenerate` (C-C4).
    """
    from app.features.plan_generation.application.dispatch_budget import generation_deadline_seconds

    deadline = datetime.now(timezone.utc) + timedelta(seconds=generation_deadline_seconds())
    digest = key_digest(idempotency_key)
    # A unique index is the final guard even if an older writer ignores the
    # advisory locks. One rollback/re-read handles that race, never model work.
    for attempt in range(2):
        try:
            if digest is not None:
                await db_in_thread(
                    lambda: _lock(
                        db, kind="intent", doctor_id=doctor_id, clinic_id=clinic_id, identity=digest
                    )
                )
                replay = await db_in_thread(
                    lambda: _receipt(
                        db,
                        doctor_id=doctor_id,
                        clinic_id=clinic_id,
                        digest=digest,
                        client_request_hash=client_request_hash,
                    )
                )
                if replay is not None:
                    await db_in_thread(db.commit)
                    return EnqueuedSubmission(
                        replay[0], False, status=replay[1], joined=replay[2], reused=replay[3]
                    )

            if patient_id is not None:
                # RC-7: a Generate for a patient whose generation is running
                # joins it (C6). Decide that from the patient, under its lock,
                # BEFORE the request is prepared: preparing assembled the full
                # Patient360 snapshot and then discarded it on every join.
                held = await db_in_thread(
                    lambda: _patient_in_flight(db, clinic_id=clinic_id, patient_id=patient_id)
                )
                if held is not None:
                    (job_id, job_status), colleague = _join_or_refuse(held, doctor_id=doctor_id)

                    def persist_join():
                        if colleague:
                            record_colleague_join(
                                db, job_id=job_id, doctor_id=doctor_id, status=job_status
                            )
                        if digest is not None:
                            db.add(
                                PlanGenerationRequestReceipt(
                                    doctor_id=doctor_id,
                                    clinic_id=clinic_id,
                                    key_sha256=digest,
                                    patient_id=int(patient_id),
                                    client_request_hash=client_request_hash,
                                    request_hash=_JOINED_BEFORE_PREPARATION,
                                    job_id=job_id,
                                )
                            )
                        db.commit()

                    await db_in_thread(persist_join)
                    return EnqueuedSubmission(job_id, False, None, job_status, True)

            from app.features.plan_generation.domain.errors import GenerationDeadlineExpired
            remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                raise GenerationDeadlineExpired("Generation submission time limit expired before admission.")
            try:
                payload, request_hash = await asyncio.wait_for(prepare_payload(), timeout=remaining)
            except TimeoutError as exc:
                # No 202 and no accepted job exists yet. Do not dispatch or
                # stamp a fresh deadline after snapshot preparation times out.
                raise GenerationDeadlineExpired("Generation submission time limit expired during preparation.") from exc
            if datetime.now(timezone.utc) >= deadline:
                raise GenerationDeadlineExpired("Generation submission time limit expired during preparation.")
            # Timestamp is execution metadata, excluded from semantic identity.
            payload = {**payload, "generation_deadline_at": deadline.isoformat()}
            await db_in_thread(
                lambda: _lock(
                    db,
                    kind="semantic",
                    doctor_id=doctor_id,
                    clinic_id=clinic_id,
                    identity=request_hash,
                )
            )

            def active_job():
                # Equal work that is still executing answers this request. An
                # ended job is never joined (C6): its outcome is final, and one
                # with unknown provider work is refused below, never resumed.
                row = (
                    db.query(PlanGenerationJob.id, PlanGenerationJob.status)
                    .filter_by(
                        doctor_id=doctor_id,
                        clinic_id=clinic_id,
                        request_hash=request_hash,
                    )
                    .filter(PlanGenerationJob.status.in_(ACTIVE_EPISODE_JOB_STATUSES))
                    .first()
                )
                if row is not None:
                    return str(row[0]), str(row[1])
                if payload.get("patient_id") is None:
                    # No patient scope to hold: the same request's ended job
                    # holds it while its provider work may still be in flight.
                    held = unresolved_request_job(
                        db, doctor_id=doctor_id, clinic_id=clinic_id, request_hash=request_hash
                    )
                    if held is not None:
                        raise _dispatch_unresolved(held)
                return None

            active = await db_in_thread(active_job)
            joined = False
            colleague_joined = False
            if active is None:
                # Resolve patient ownership before the short global capacity
                # section; unrelated clinics must not wait behind patient locks.
                in_flight = await db_in_thread(
                    lambda: _patient_in_flight(
                        db, clinic_id=clinic_id, patient_id=payload.get("patient_id")
                    )
                )
                if in_flight is not None:
                    active, colleague_joined = _join_or_refuse(in_flight, doctor_id=doctor_id)
                    joined = True
            reused = False
            if active is None and not regenerate:
                # HX C-C4, D-16, A F8#12: identical input (same request hash,
                # same chart snapshot, same policy) whose plan succeeded is
                # answered by that plan. A new paid run of the same input is
                # the doctor's explicit Regenerate.
                active = await db_in_thread(
                    lambda: _plan_from_same_input(
                        db,
                        doctor_id=doctor_id,
                        clinic_id=clinic_id,
                        patient_id=payload.get("patient_id"),
                        request_hash=request_hash,
                    )
                )
                reused = active is not None
            created = active is None
            if active is not None:
                job_id = str(active[0])
                job_status = str(active[1])
            else:
                if datetime.now(timezone.utc) >= deadline:
                    raise GenerationDeadlineExpired("Generation submission time limit expired before acceptance.")
                record = await SqlJobRepo(db, commit_on_write=False).create(
                    doctor_id=doctor_id,
                    clinic_id=clinic_id,
                    request_payload=payload,
                    request_hash=request_hash,
                    fresh_submission=digest is not None,
                )
                job_id = record.job_id
                job_status = record.status

            def persist():
                if colleague_joined:
                    # The durable grant that lets this doctor read the job
                    # they joined (routes.job_owner_for_reader). Committed with
                    # the receipt; the job and its owner are unchanged.
                    record_colleague_join(db, job_id=job_id, doctor_id=doctor_id, status=job_status)
                if digest is not None:
                    db.add(
                        PlanGenerationRequestReceipt(
                            doctor_id=doctor_id,
                            clinic_id=clinic_id,
                            key_sha256=digest,
                            patient_id=int(payload["patient_id"]),
                            client_request_hash=client_request_hash,
                            request_hash=_REUSED_PLAN_FROM_SAME_INPUT if reused else request_hash,
                            job_id=job_id,
                        )
                    )
                db.commit()

            await db_in_thread(persist)
            return EnqueuedSubmission(
                job_id, created, payload if created else None, job_status, joined, reused
            )
        except (IntegrityError, GenerationEpisodeInFlight):
            await db_in_thread(db.rollback)
            if attempt:
                raise
        except BaseException:
            await db_in_thread(db.rollback)
            raise
    raise AssertionError("unreachable")
