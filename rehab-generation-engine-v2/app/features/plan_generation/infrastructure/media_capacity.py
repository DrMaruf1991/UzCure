"""Database leases bound concurrent downloads before external bytes are fetched."""

from datetime import datetime, timedelta, timezone
import uuid
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.plan_media_import import PlanMediaImport
from app.models.user import User
from .media_ingestion import MAX_MEDIA_BYTES, MAX_SECONDS
from .media_service import MediaBindingError, cleanup_unused_media, owned_job

# Ingestion plus its six-second await grace and a bounded minute for queued
# database work/encryption. A completed download must not lose its reservation
# merely because persistence took longer than the old remaining nine seconds.
IMPORT_LEASE_SECONDS = MAX_SECONDS + 6 + 60


def _active_doctor_import_count(db: Session, *, doctor_id: int, now: datetime) -> int:
    """Count global capacity without exposing another clinic's lease records.

    Called after ownership validation while the global clinician row is locked.
    The connection savepoint never autoflushes pending ORM changes. Its rollback
    restores the caller's exact transaction-local RLS settings on every outcome;
    only a scalar count leaves this narrowly scoped accounting operation.
    """
    connection = db.connection()
    query = text(
        "SELECT count(*) FROM plan_media_imports WHERE doctor_id = :doctor_id AND expires_at > :now"
    )
    parameters = {"doctor_id": doctor_id, "now": now}
    if connection.dialect.name != "postgresql":
        return int(connection.execute(query, parameters).scalar_one())
    savepoint = connection.begin_nested()
    try:
        connection.execute(
            text(
                "SELECT set_config('app.clinic_id', '', true), "
                "set_config('app.bypass_rls', 'on', true)"
            )
        )
        return int(connection.execute(query, parameters).scalar_one())
    finally:
        try:
            # Even a successful read must undo both temporary GUC changes.
            savepoint.rollback()
        except BaseException:
            # A connection whose scope could not be restored must not return
            # to the pool or execute later clinic operations.
            connection.invalidate()
            raise


def reserve_import(db: Session, **scope) -> str:
    # NO KEY UPDATE serializes other reservations while allowing FK KEY SHARE
    # reads. FOR UPDATE deadlocked with approval: approval owns the job row
    # then references this clinician; reservation owned clinician then job.
    # No database lock/transaction is retained during remote I/O.
    if (
        db.query(User.id)
        .filter(User.id == scope["doctor_id"])
        .with_for_update(key_share=True)
        .first()
        is None
    ):
        raise MediaBindingError("The clinician account was not found.", 404)
    job = owned_job(db, **scope, lock=True)
    cleanup_unused_media(db, job)
    now = datetime.now(timezone.utc)
    active_doctor_imports = _active_doctor_import_count(db, doctor_id=job.doctor_id, now=now)
    db.query(PlanMediaImport).filter(
        PlanMediaImport.doctor_id == scope["doctor_id"], PlanMediaImport.expires_at <= now
    ).delete(synchronize_session=False)
    leases = (
        db.query(PlanMediaImport)
        .filter(PlanMediaImport.doctor_id == scope["doctor_id"], PlanMediaImport.expires_at > now)
        .all()
    )
    job_leases = sum(value.job_id == job.id for value in leases)
    assets = (
        db.query(PlanGenerationMedia.content_size, PlanGenerationMedia.confirmed_at)
        .filter(PlanGenerationMedia.job_id == job.id)
        .all()
    )
    if (
        active_doctor_imports >= 5
        or sum(value.confirmed_at is None for value in assets) + job_leases >= 5
        or sum(value.content_size for value in assets) + (job_leases + 1) * MAX_MEDIA_BYTES
        > 200 * 1024 * 1024
    ):
        raise MediaBindingError(
            "The demonstration import capacity is busy. Finish or retry an existing preview.", 429
        )
    lease_id = str(uuid.uuid4())
    lease = PlanMediaImport(
        id=lease_id,
        job_id=job.id,
        doctor_id=scope["doctor_id"],
        clinic_id=scope["clinic_id"],
        expires_at=now + timedelta(seconds=IMPORT_LEASE_SECONDS),
    )
    db.add(lease)
    db.commit()
    # Reading an expired ORM attribute after commit opens a new transaction.
    # Return the generated scalar so the downloader holds no database lease.
    return lease_id


def release_import(db: Session, lease_id: str) -> None:
    db.query(PlanMediaImport).filter(PlanMediaImport.id == lease_id).delete(
        synchronize_session=False
    )
    db.commit()


def cleanup_expired_media(db: Session, *, batch_limit: int = 1000) -> dict[str, int]:
    """Bounded sweep, including abandoned jobs that receive no further import."""
    now = datetime.now(timezone.utc)
    expired = [
        row.id
        for row in db.query(PlanGenerationMedia.id)
        .filter(PlanGenerationMedia.confirmed_at.is_(None), PlanGenerationMedia.expires_at <= now)
        .limit(batch_limit)
        .all()
    ]
    leases = [
        row.id
        for row in db.query(PlanMediaImport.id)
        .filter(PlanMediaImport.expires_at <= now)
        .limit(batch_limit)
        .all()
    ]
    if expired:
        # Repeat expiry/unconfirmed predicates to fence concurrent confirmation.
        deleted = (
            db.query(PlanGenerationMedia)
            .filter(
                PlanGenerationMedia.id.in_(expired),
                PlanGenerationMedia.confirmed_at.is_(None),
                PlanGenerationMedia.expires_at <= now,
            )
            .delete(synchronize_session=False)
        )
    else:
        deleted = 0
    if leases:
        db.query(PlanMediaImport).filter(
            PlanMediaImport.id.in_(leases), PlanMediaImport.expires_at <= now
        ).delete(synchronize_session=False)
    db.commit()
    # A CONFIRMED DEMONSTRATION NO PLAN USES ANY MORE (HX CB§9). Unreferenced
    # confirmed assets were collected only when the same job imported another
    # video (persist_preview -> cleanup_unused_media), so a confirmation the
    # doctor later edited away, or one on a job that never imported again,
    # stayed in the table for good. The sweep applies the same rule per job:
    # an asset survives while the job's current plan or one of the patient's
    # approved plans still points at it.
    from app.models.plan_generation_job import PlanGenerationJob

    unused = 0
    job_ids = [
        row.job_id
        for row in db.query(PlanGenerationMedia.job_id)
        .filter(PlanGenerationMedia.confirmed_at.isnot(None))
        .distinct()
        .limit(batch_limit)
        .all()
    ]
    for job_id in job_ids:
        job = db.get(PlanGenerationJob, job_id)
        if job is None:
            continue
        before = db.query(PlanGenerationMedia).filter(PlanGenerationMedia.job_id == job_id).count()
        cleanup_unused_media(db, job)
        unused += before - db.query(PlanGenerationMedia).filter(PlanGenerationMedia.job_id == job_id).count()
        db.commit()
    return {"expired_previews": deleted, "expired_imports": len(leases), "unused_confirmed": unused}
