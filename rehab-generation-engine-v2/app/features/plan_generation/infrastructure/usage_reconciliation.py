"""Idempotent physical-ledger replay into canonical monitoring after interruption."""

from __future__ import annotations

from typing import Any

from app.features.plan_generation.application.call_ledger import (
    NEVER_SENT_OUTCOMES,
    EVALUATION_LEDGER_PREFIX,
    EVALUATION_PURPOSE,
)
from app.models.llm_usage_log import LLMUsageLog
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from app.services.monitoring import log_llm_usage

_CALL_COLUMNS = (
    "id",
    "attempt_no",
    "stage",
    "outcome",
    "provider",
    "model",
    "input_tokens",
    "output_tokens",
    "estimated_cost_usd",
    "latency_ms",
    "started_at",
    "provider_observation_json",
)


def _log_physical_call(
    db: Any,
    row: Any,
    *,
    job_id: str,
    endpoint: str,
    user_id: Any = None,
    patient_id: Any = None,
    clinic_id: Any = None,
) -> None:
    """One canonical usage row for one physical call, keyed by its id (an upsert)."""
    log_llm_usage(
        db,
        provider=row.provider or "unknown",
        model=row.model or "unknown",
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        estimated_cost_usd=float(row.estimated_cost_usd)
        if row.estimated_cost_usd is not None
        else None,
        latency_ms=row.latency_ms,
        success=row.outcome == "completed",
        user_id=user_id,
        patient_id=patient_id,
        clinic_id=clinic_id,
        job_id=job_id,
        attempt_no=row.attempt_no,
        stage=row.stage,
        outcome=row.outcome,
        endpoint=endpoint,
        physical_call_id=row.id,
        occurred_at=row.started_at,
        usage_basis=(row.provider_observation_json or {}).get("usage_basis") or "unknown",
    )


def reconcile_canonical_job_usage(db: Any, *, job_id: str) -> dict[str, int]:
    subject = (
        db.query(
            PlanGenerationJob.doctor_id, PlanGenerationJob.patient_id, PlanGenerationJob.clinic_id
        )
        .filter(PlanGenerationJob.id == job_id)
        .one_or_none()
    )
    if subject is None:
        return {"linked_calls": 0, "legacy_ambiguous_calls": 0}
    reconcile_terminal_job_summary(db, job_id=job_id)
    legacy_attempts = {
        value[0]
        for value in db.query(LLMUsageLog.attempt_no)
        .filter(
            LLMUsageLog.job_id == job_id,
            LLMUsageLog.physical_call_id.is_(None),
        )
        .all()
    }
    columns = [getattr(PlanGenerationCall, name) for name in _CALL_COLUMNS]
    calls = (
        db.query(*columns)
        .filter(PlanGenerationCall.job_id == job_id)
        .order_by(PlanGenerationCall.id)
        .all()
    )
    ambiguous = 0
    for row in calls:
        if row.outcome in NEVER_SENT_OUTCOMES:
            continue  # measured local input was never a provider request
        if None in legacy_attempts or row.attempt_no in legacy_attempts:
            # An old aggregate has no dispatch identity. Matching by amount or
            # stage would invent lineage and may double-count historical spend.
            ambiguous += 1
            continue
        _log_physical_call(
            db,
            row,
            job_id=job_id,
            endpoint="plan_v2",
            user_id=subject.doctor_id,
            patient_id=subject.patient_id,
            clinic_id=subject.clinic_id,
        )
    return {"linked_calls": _linked_calls(db, job_id), "legacy_ambiguous_calls": ambiguous}


def reconcile_canonical_evaluation_usage(db: Any, *, ledger_key: str) -> dict[str, int]:
    """Replay an evaluation run's settled physical calls into canonical usage rows.

    A run has no job, doctor, patient or clinic: its spend is platform spend,
    attributable to the run by job_id (its ledger key, `eval:<run_id>`) and
    endpoint "evaluation", so `get_cost_summary` and the admin AI metrics see
    it. A call still pending is a sibling request in flight; its own settlement
    replays it. A context-overflow row was never sent.
    """
    if not ledger_key.startswith(EVALUATION_LEDGER_PREFIX):
        raise ValueError(f"not an evaluation ledger key: {ledger_key!r}")
    columns = [getattr(PlanGenerationCall, name) for name in _CALL_COLUMNS]
    calls = (
        db.query(*columns)
        .filter(
            PlanGenerationCall.job_id == ledger_key,
            PlanGenerationCall.outcome.notin_(("pending", *sorted(NEVER_SENT_OUTCOMES))),
        )
        .order_by(PlanGenerationCall.id)
        .all()
    )
    for row in calls:
        _log_physical_call(db, row, job_id=ledger_key, endpoint=EVALUATION_PURPOSE)
    return {"linked_calls": _linked_calls(db, ledger_key)}


def _linked_calls(db: Any, job_id: str) -> int:
    return (
        db.query(LLMUsageLog.id)
        .filter(
            LLMUsageLog.job_id == job_id,
            LLMUsageLog.physical_call_id.is_not(None),
        )
        .count()
    )


# How far back the sweep looks for a finished job whose canonical usage rows
# were never written, and how many it replays per pass. Bounds the scan; a job
# older than this was either replayed long ago or is a legacy row that cannot
# be replayed without inventing lineage.
REPLAY_WINDOW_HOURS = 48
REPLAY_JOBS_PER_SWEEP = 20


def replay_unlogged_terminal_usage(
    db: Any, *, limit: int = REPLAY_JOBS_PER_SWEEP, window_hours: int = REPLAY_WINDOW_HOURS
) -> list[str]:
    """Replay the call ledger of finished jobs whose usage rows were lost.

    The worker writes canonical usage rows in its terminal `finally`, once,
    after every outage retry of the terminal write has already been spent. A
    database outage longer than that window lost every usage row of the job
    (ledger OM-14), so the cost alert never saw spend the provider billed. The
    call ledger itself survives -- each row was reserved before its request and
    finalised through an outage of its own -- so the rows are rebuilt from it,
    here, on the sweep's clock. `reconcile_canonical_job_usage` is an upsert
    keyed on the physical call id: replaying twice writes nothing twice, and a
    job whose rows exist is never selected.

    Only jobs that are no longer generating: a running job's owner replays its
    own ledger at the end.
    """
    from datetime import datetime, timedelta, timezone

    since = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    unlogged = (
        db.query(PlanGenerationCall.job_id)
        .join(PlanGenerationJob, PlanGenerationJob.id == PlanGenerationCall.job_id)
        .outerjoin(LLMUsageLog, LLMUsageLog.physical_call_id == PlanGenerationCall.id)
        .filter(
            PlanGenerationJob.status.notin_(("queued", "running")),
            PlanGenerationCall.started_at >= since,
            PlanGenerationCall.outcome.notin_(("pending", *sorted(NEVER_SENT_OUTCOMES))),
            ((LLMUsageLog.id.is_(None)) | (LLMUsageLog.usage_basis.is_(None))),
        )
        .distinct()
        .limit(limit)
        .all()
    )
    replayed: list[str] = []
    for (job_id,) in unlogged:
        reconcile_canonical_job_usage(db, job_id=job_id)
        replayed.append(str(job_id))
    return replayed


def apply_job_usage_summary(row, calls, *, current=None):
    """Apply a physical-receipt summary to an already locked/authorized job.

    Never commits, creates a claim, changes clinical state, or consumes quota.
    Both the owning worker and expiry settlement use this same calculation.
    """
    from app.features.plan_generation.application.durable_usage import reconcile_durable_usage
    reconciled = reconcile_durable_usage(
        calls, current=current or {}, attempt_no=int(row.attempt_count or 1),
        prior_stages=row.stage_usage_json,
        prior_totals={name: getattr(row, name) for name in
                      ("input_tokens", "output_tokens", "cache_read_tokens", "estimated_cost_usd")}
                     | {"model_route": row.model},
    )
    wholly_unknown = bool(reconciled.get("physical_calls") and
                          reconciled.get("unknown_usage_calls") == reconciled.get("physical_calls"))
    incomplete_lineage = any(stage.get("ledger_coverage_incomplete") or
                             stage.get("unknown_usage_calls") is None
                             for stage in (reconciled.get("by_stage") or {}).values())
    for name in ("input_tokens", "output_tokens", "cache_read_tokens", "estimated_cost_usd"):
        value = reconciled.get(name)
        unknown_zero = not value and (wholly_unknown or (getattr(row, name) is None and incomplete_lineage))
        setattr(row, name, None if unknown_zero else float(value or 0)
                if name == "estimated_cost_usd" else int(value or 0))
    row.model = str(reconciled.get("model_route") or "") or None
    row.stage_usage_json = reconciled.get("by_stage")


def reconcile_terminal_job_summary(db, *, job_id):
    """Reconcile terminal accounting under row lock, without worker impersonation."""
    from sqlalchemy.orm import load_only
    summary_columns = [getattr(PlanGenerationJob, name) for name in (
        "id", "status", "attempt_count", "input_tokens", "output_tokens", "cache_read_tokens",
        "estimated_cost_usd", "model", "stage_usage_json",
    )]
    row = db.query(PlanGenerationJob).options(load_only(*summary_columns)).filter(
        PlanGenerationJob.id == job_id,
        PlanGenerationJob.status.notin_(("queued", "running")),
    ).with_for_update().one_or_none()
    if row is None:
        return False
    columns = [getattr(PlanGenerationCall, name) for name in (
        "id", "attempt_no", "stage", "outcome", "model", "input_tokens", "output_tokens",
        "cached_tokens", "reasoning_tokens", "latency_ms", "estimated_cost_usd", "provider_observation_json",
    )]
    calls = [dict(item._mapping) for item in db.query(*columns).filter(
        PlanGenerationCall.job_id == job_id).order_by(PlanGenerationCall.id).all()]
    if calls:
        apply_job_usage_summary(row, calls)
    return True
