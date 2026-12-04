"""Idempotent physical-ledger replay into canonical monitoring after interruption."""

from __future__ import annotations

from typing import Any

from app.features.plan_generation.application.call_ledger import (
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
        if row.outcome in {"context_overflow", "budget_refused"}:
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
            PlanGenerationCall.outcome.notin_(("pending", "context_overflow", "budget_refused")),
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
