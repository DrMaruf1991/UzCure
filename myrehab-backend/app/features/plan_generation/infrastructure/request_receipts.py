"""Atomic job/episode/intent creation, with durable replay before chart capture."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from sqlalchemy import text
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
) -> tuple[str, str, bool] | None:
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
    # A receipt that names another request's job was answered by a join (C6);
    # its replay answers the same way.
    return str(job[0]), str(job[1]), row.request_hash != job[2]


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
    # Joined exactly as _receipt answers the POST replay (C6).
    return EnqueuedSubmission(str(row[0]), False, status=str(row[1]), joined=row[3] != row[2])


async def enqueue_submission(
    db: Any,
    *,
    doctor_id: int,
    clinic_id: int,
    idempotency_key: str | None,
    client_request_hash: str,
    prepare_payload: Callable[[], Awaitable[tuple[dict[str, Any], str]]],
) -> EnqueuedSubmission:
    """Replay one intent forever; alias equal active work; refresh fresh intents.

    Lock order is intent, semantic payload, patient episode, admission mutex. No lock spans a
    provider call. Job, episode, and receipt commit together before scheduling.
    Only fresh intents invoke prepare_payload and capture current Patient360.
    """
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
                    return EnqueuedSubmission(replay[0], False, status=replay[1], joined=replay[2])

            payload, request_hash = await prepare_payload()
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
            if active is None:
                # Resolve patient ownership before the short global capacity
                # section; unrelated clinics must not wait behind patient locks.
                in_flight = await db_in_thread(
                    lambda: _patient_in_flight(
                        db, clinic_id=clinic_id, patient_id=payload.get("patient_id")
                    )
                )
                if in_flight is not None:
                    if in_flight[2] != int(doctor_id):
                        # Job routes are scoped to the doctor who created the
                        # job, so its id would be unreadable to this caller.
                        raise PatientGenerationInFlight(
                            "A generation for this patient is already in progress "
                            "for another doctor."
                        )
                    if in_flight[1] not in ACTIVE_EPISODE_JOB_STATUSES:
                        # Joining an ended job answered a new intent with a
                        # dead one (audit C, C8). It holds the patient until
                        # its request can no longer be in flight; then a new
                        # intent is admitted as a fresh job.
                        raise _dispatch_unresolved(in_flight)
                    active, joined = in_flight[:2], True
            created = active is None
            if active is not None:
                job_id = str(active[0])
                job_status = str(active[1])
            else:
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
                if digest is not None:
                    db.add(
                        PlanGenerationRequestReceipt(
                            doctor_id=doctor_id,
                            clinic_id=clinic_id,
                            key_sha256=digest,
                            patient_id=int(payload["patient_id"]),
                            client_request_hash=client_request_hash,
                            request_hash=request_hash,
                            job_id=job_id,
                        )
                    )
                db.commit()

            await db_in_thread(persist)
            return EnqueuedSubmission(
                job_id, created, payload if created else None, job_status, joined
            )
        except (IntegrityError, GenerationEpisodeInFlight):
            await db_in_thread(db.rollback)
            if attempt:
                raise
        except BaseException:
            await db_in_thread(db.rollback)
            raise
    raise AssertionError("unreachable")
