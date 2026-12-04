"""Bound durable outstanding generation work, not clinical eligibility.

Limits are operational configuration chosen from measured capacity. There are
no application defaults. Existing accepted intent/recovery does not acquire a
second reservation. Occupancy comes from queued/running states, not a counter.
"""

from __future__ import annotations

from sqlalchemy import func, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.db.generation_admission import LOCK_ID, LOCK_NAMESPACE
from app.models.plan_generation_job import PlanGenerationJob


class GenerationAdmissionError(RuntimeError):
    code = "GENERATION_QUEUE_FULL"


class GenerationCapacityNotConfigured(GenerationAdmissionError):
    code = "GENERATION_CAPACITY_NOT_CONFIGURED"


def capacity_configuration():
    settings = get_settings()
    global_limit = settings.PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT
    clinic_limit = settings.PLAN_GENERATION_ADMISSION_CLINIC_LIMIT
    retry_after = settings.PLAN_GENERATION_ADMISSION_RETRY_AFTER_SECONDS
    valid = (
        type(global_limit) is int
        and global_limit > 0
        and type(clinic_limit) is int
        and 0 < clinic_limit <= global_limit
        and type(retry_after) is int
        and retry_after > 0
    )
    return {
        "configured": valid,
        "global_limit": global_limit,
        "clinic_limit": clinic_limit,
        "retry_after_seconds": retry_after,
    }


def lock_admission(db):
    """Common order: patient/episode, mutable job, then short admission mutex."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:namespace, :key)"),
            {"namespace": LOCK_NAMESPACE, "key": LOCK_ID},
        )
    elif db.get_bind().dialect.name == "sqlite":
        # Test/local SQLite obtains its database writer reservation before the
        # count. This changes no rows and never substitutes for PostgreSQL RLS.
        db.execute(text("UPDATE plan_generation_jobs SET id=id WHERE 0"))
    else:
        raise GenerationCapacityNotConfigured("Unsupported queue admission database")


def require_capacity(db, *, clinic_id):
    config = capacity_configuration()
    if not config["configured"]:
        raise GenerationCapacityNotConfigured(
            "Measured generation capacity has not been configured"
        )
    if db.get_bind().dialect.name == "postgresql":
        try:
            lock_admission(db)
            outcome = db.execute(
                text(
                    "SELECT public.check_generation_admission(:clinic, :global_limit, :clinic_limit)"
                ),
                {
                    "clinic": clinic_id,
                    "global_limit": config["global_limit"],
                    "clinic_limit": config["clinic_limit"],
                },
            ).scalar_one()
        except SQLAlchemyError as exc:
            # Missing migration/grant or unavailable database must never select
            # a tenant-scoped fallback count or admit unbounded work. Caller
            # rolls back the entire graph; transport exposes no SQL details.
            raise GenerationCapacityNotConfigured(
                "Authoritative generation admission guard is unavailable"
            ) from exc
    else:
        lock_admission(db)
        total, tenant = (
            db.query(
                func.count(PlanGenerationJob.id),
                func.count(PlanGenerationJob.id).filter(PlanGenerationJob.clinic_id == clinic_id),
            )
            .filter(PlanGenerationJob.status.in_(("queued", "running")))
            .one()
        )
        outcome = (
            "global_full"
            if total >= config["global_limit"]
            else "clinic_full"
            if tenant >= config["clinic_limit"]
            else "available"
        )
    if outcome in ("not_configured", "configuration_mismatch"):
        raise GenerationCapacityNotConfigured(
            "Operator capacity authority is missing or does not match API configuration"
        )
    if outcome in ("global_full", "clinic_full"):
        raise GenerationAdmissionError(
            "Generation queue is at capacity; retry the same intent later"
        )
    if outcome != "available":
        raise GenerationCapacityNotConfigured(
            "Generation admission guard returned an invalid outcome"
        )


def authoritative_capacity_configuration(connection):
    """Readiness attests DB authority as well as expected environment values."""
    config = capacity_configuration()
    if not config["configured"]:
        return {**config, "authority": "environment_not_configured"}
    if connection.dialect.name != "postgresql":
        return {**config, "configured": False, "authority": "unsupported_database"}
    try:
        outcome = connection.execute(text(
            "SELECT public.generation_admission_configuration(:global_limit,:clinic_limit)"
        ), {"global_limit": config["global_limit"], "clinic_limit": config["clinic_limit"]}).scalar_one()
    except SQLAlchemyError:
        return {**config, "configured": False, "authority": "guard_unavailable"}
    return {**config, "configured": outcome == "configured", "authority": outcome}
