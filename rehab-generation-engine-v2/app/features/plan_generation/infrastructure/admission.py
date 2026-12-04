"""Bound durable outstanding generation work, not clinical eligibility.

Limits are operational configuration chosen from measured capacity. The
application ships the measured staging limits as safe defaults (HX L-25/L-26,
config.py); an operator setting overrides them. Since NEVER-FAIL (owner
2026-10-04) the bound is watched, never a refusal: over it, or unconfigured,
the job is accepted and waits queued, and the operator is alerted. Existing accepted intent/recovery does not acquire a
second reservation. Occupancy comes from queued/running states, not a counter.
"""

from __future__ import annotations

import logging

from sqlalchemy import func, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.db.generation_admission import LOCK_ID, LOCK_NAMESPACE
from app.models.plan_generation_job import PlanGenerationJob


logger = logging.getLogger(__name__)


class GenerationAdmissionError(RuntimeError):
    code = "GENERATION_QUEUE_FULL"


class GenerationCapacityNotConfigured(GenerationAdmissionError):
    code = "GENERATION_CAPACITY_NOT_CONFIGURED"


# The rolling window of the clinic's daily generation budget (RC-5).
DAILY_BUDGET_WINDOW_SECONDS = 24 * 60 * 60


def clinic_spend_in_window(db, *, clinic_id, now=None) -> float:
    """Recorded provider spend of this clinic's generations in the last 24 h.

    Every physical call row with a recorded cost counts, failed and timed-out
    ones included (a timed-out request is recorded at its reserved estimate,
    decision OM-3). Read through the job, which carries the clinic.
    """
    from datetime import datetime, timedelta, timezone

    from app.models.plan_generation_call import PlanGenerationCall

    since = (now or datetime.now(timezone.utc)) - timedelta(seconds=DAILY_BUDGET_WINDOW_SECONDS)
    total = (
        db.query(func.coalesce(func.sum(PlanGenerationCall.estimated_cost_usd), 0))
        .join(PlanGenerationJob, PlanGenerationJob.id == PlanGenerationCall.job_id)
        .filter(PlanGenerationJob.clinic_id == clinic_id, PlanGenerationCall.started_at >= since)
        .scalar()
    )
    return float(total or 0)


def note_daily_budget(db, *, clinic_id) -> bool:
    """Watch the clinic's 24-hour spend against its budget (RC-5); never refuse a generation.

    Owner decision RC-5 / NEVER-FAIL (ledger/decisions.md): a spend threshold may not stop a patient's
    plan. Reaching it raises the operator alert (the alertable `plan_generation_operator_alert` line) and a
    four-language in-app notice to the clinic's administrators, staged in the caller's transaction
    (generation_notifications.queue_daily_budget_notice; once per administrator per day). Until
    2026-10-05 only a WARNING line was written: the administrators' alert the decision names had no
    sender, and log alerting keys on the operator-alert prefix, not on that line. Returns whether the
    budget is reached.
    """
    # A stand-in settings object (tests) without the field states no budget.
    budget = getattr(get_settings(), "PLAN_GENERATION_CLINIC_DAILY_BUDGET_USD", None)
    if budget is None:
        return False
    spend = clinic_spend_in_window(db, clinic_id=clinic_id)
    if spend < float(budget):
        return False
    logger.warning(
        "plan_generation_clinic_daily_budget_reached clinic_id=%s spend_usd=%.2f budget_usd=%.2f",
        clinic_id, spend, float(budget),
    )
    from app.features.plan_generation.application.operator_alert import operator_alert
    from app.services.generation_notifications import queue_daily_budget_notice

    operator_alert(
        "GENERATION_DAILY_BUDGET_REACHED",
        clinic_id=clinic_id, spend_usd=round(spend, 2), budget_usd=round(float(budget), 2),
    )
    queue_daily_budget_notice(db, clinic_id=clinic_id, budget_usd=float(budget))
    return True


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


def require_capacity(db, *, clinic_id) -> str:
    """Watch the outstanding-work bound; never refuse a generation (NEVER-FAIL e1, e2).

    Owner decision NEVER-FAIL (ledger/decisions.md): admission never refuses a
    generation. A full queue, missing or mismatched operator capacity, or an
    unavailable database guard used to answer 503 and create nothing, so the
    doctor's request was lost. The request is now always accepted and the job
    waits `queued`; the dispatcher's own concurrency is what bounds running
    work. What the bound would have said is an operator alert, and is returned
    ("available", "global_full", "clinic_full", "not_configured", ...) so a
    caller or test can read it. The admission lock is still taken, so admission
    stays serialised exactly as before.
    """
    from app.features.plan_generation.application.operator_alert import operator_alert

    config = capacity_configuration()
    # New paid work only: a fresh job and a manual retry both pass here; a
    # join, a replay and a reused plan never do (RC-5). Watched, never refused.
    note_daily_budget(db, clinic_id=clinic_id)
    if not config["configured"]:
        operator_alert("GENERATION_CAPACITY_NOT_CONFIGURED", clinic_id=clinic_id, authority="environment")
        return "not_configured"
    if db.get_bind().dialect.name == "postgresql":
        try:
            # A savepoint: a missing guard function must not abort the
            # transaction that is about to record the doctor's request.
            with db.begin_nested():
                lock_admission(db)
                # A session without a clinic (a script or background enqueue:
                # rls_session sets only app.bypass_rls) names the job's clinic
                # for this one call, and gets its own setting back after it.
                # The guard requires a restricted caller to name its clinic and
                # ignores the bypass, so such a session got 'scope mismatch',
                # i.e. guard_unavailable for every job it queued (OM-32). A
                # session bound to another clinic is not rescoped: it is refused.
                bound = db.execute(
                    text("SELECT COALESCE(current_setting('app.clinic_id', true), '')")
                ).scalar()
                if not bound:
                    db.execute(
                        text("SELECT set_config('app.clinic_id', :clinic, true)"),
                        {"clinic": str(int(clinic_id))},
                    )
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
                if not bound:
                    db.execute(text("SELECT set_config('app.clinic_id', '', true)"))
        except SQLAlchemyError:
            # Missing migration/grant or unavailable guard: never a tenant
            # fallback count, never a refusal; the operator repairs it.
            operator_alert("GENERATION_CAPACITY_NOT_CONFIGURED", clinic_id=clinic_id, authority="guard_unavailable")
            return "guard_unavailable"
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
    if outcome in ("global_full", "clinic_full"):
        operator_alert("GENERATION_QUEUE_OVER_CAPACITY", clinic_id=clinic_id, bound=outcome)
    elif outcome != "available":
        operator_alert("GENERATION_CAPACITY_NOT_CONFIGURED", clinic_id=clinic_id, authority=str(outcome))
    return str(outcome)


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
