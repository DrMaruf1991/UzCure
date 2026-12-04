"""
Production Monitoring Service — Structured logging + cost tracking.
"""

import json
import logging
from datetime import datetime, timezone, timedelta
from sqlalchemy.orm import Session
from sqlalchemy import and_, case, func, null, or_

from app.models.llm_usage_log import LLMUsageLog

logger = logging.getLogger(__name__)


def _engine_version_of(db: Session, physical_call_id: int | None) -> str | None:
    """D8: a usage row names the build of the call it copies, else the running build.

    A copy written or reconciled by a later deploy must not claim the call as
    that deploy's. Both come from app.core.runtime_identity (the one source).
    """
    from app.core.runtime_identity import ENGINE_VERSION_LABEL_LENGTH, engine_version_label

    if physical_call_id is not None:
        from app.models.plan_generation_call import PlanGenerationCall

        # Observation only: a failed lookup must never cost the usage row, and
        # must never leave the caller's transaction aborted (savepoint).
        try:
            with db.begin_nested():
                commit = (
                    db.query(PlanGenerationCall.engine_commit)
                    .filter(PlanGenerationCall.id == physical_call_id)
                    .scalar()
                )
        except Exception:  # noqa: BLE001 - the copy keeps the running build's label
            commit = None
        if commit:
            return commit[:ENGINE_VERSION_LABEL_LENGTH]
    return engine_version_label()


def log_llm_usage(
    db: Session,
    provider: str,
    model: str,
    input_tokens: int | None,
    output_tokens: int | None,
    latency_ms: int,
    estimated_cost_usd: float | None,
    success: bool = True,
    error_message: str = None,
    user_id: int = None,
    patient_id: int = None,
    clinic_id: int = None,
    endpoint: str = None,
    engine_version: str = None,
    failover_chain: list = None,
    job_id: str = None,
    attempt_no: int = None,
    stage: str = None,
    outcome: str = None,
    physical_call_id: int | None = None,
    occurred_at: datetime | None = None,
    usage_basis: str | None = None,
):
    """Log a single LLM API call."""
    try:
        if engine_version is None:
            engine_version = _engine_version_of(db, physical_call_id)
        values = dict(
            user_id=user_id,
            patient_id=patient_id,
            clinic_id=clinic_id,
            job_id=job_id,
            attempt_no=attempt_no,
            stage=stage,
            outcome=outcome,
            usage_basis=usage_basis,
            provider=provider,
            model=model,
            endpoint=endpoint,
            # Explicit SQL NULL bypasses the legacy ORM defaults of zero.
            # Missing provider usage must survive the canonical write.
            input_tokens=input_tokens if input_tokens is not None else null(),
            output_tokens=output_tokens if output_tokens is not None else null(),
            total_tokens=(
                input_tokens + output_tokens
                if input_tokens is not None and output_tokens is not None
                else null()
            ),
            estimated_cost_usd=estimated_cost_usd if estimated_cost_usd is not None else null(),
            latency_ms=latency_ms,
            success=success,
            error_message=error_message[:500] if error_message else None,
            engine_version=engine_version,
            failover_chain=json.dumps(failover_chain) if failover_chain else None,
        )
        if occurred_at is not None:
            values["created_at"] = occurred_at
        if physical_call_id is not None:
            values["physical_call_id"] = physical_call_id
            if db.get_bind().dialect.name == "postgresql":
                from sqlalchemy.dialects.postgresql import insert
            else:
                from sqlalchemy.dialects.sqlite import insert
            statement = insert(LLMUsageLog).values(**values)
            excluded = statement.excluded
            updates = {key: getattr(excluded, key) for key in values if key != "physical_call_id"}
            for key in ("input_tokens", "output_tokens", "total_tokens", "estimated_cost_usd"):
                updates[key] = func.coalesce(getattr(excluded, key), getattr(LLMUsageLog, key))
            updates["usage_basis"] = case(
                (excluded.usage_basis.in_(("provider_reported", "reserved_estimate")), excluded.usage_basis),
                else_=func.coalesce(LLMUsageLog.usage_basis, excluded.usage_basis),
            )
            # A concurrent stale snapshot of a pending dispatch cannot erase
            # later confirmed completion/usage. Replays share one unique row.
            db.execute(
                statement.on_conflict_do_update(
                    index_elements=[LLMUsageLog.physical_call_id],
                    set_=updates,
                    where=or_(LLMUsageLog.outcome == "pending", excluded.outcome != "pending"),
                )
            )
        else:
            db.add(LLMUsageLog(**values))
        db.commit()
    except Exception as e:
        logger.error(f"[Monitoring] Failed to log LLM usage: {e}")
        db.rollback()


def get_cost_summary(db: Session, days: int = 30) -> dict:
    """Get cost summary for the last N days."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    rows = (
        db.query(
            LLMUsageLog.provider,
            func.count(LLMUsageLog.id).label("calls"),
            func.sum(LLMUsageLog.total_tokens).label("total_tokens"),
            func.sum(LLMUsageLog.estimated_cost_usd).label("total_cost"),
            func.avg(LLMUsageLog.latency_ms).label("avg_latency"),
            func.sum(func.cast(LLMUsageLog.usage_basis == "reserved_estimate", Integer)).label("estimated_usage_calls"),
            func.sum(func.cast(or_(LLMUsageLog.usage_basis.is_(None), LLMUsageLog.usage_basis == "unknown"), Integer)).label("unknown_basis_calls"),
            func.sum(func.cast(LLMUsageLog.success == False, Integer)).label("failures"),
            func.sum(func.cast(LLMUsageLog.estimated_cost_usd.is_(None), Integer)).label(
                "unknown_cost_calls"
            ),
            func.sum(
                func.cast(
                    or_(
                        LLMUsageLog.input_tokens.is_(None),
                        LLMUsageLog.output_tokens.is_(None),
                        LLMUsageLog.estimated_cost_usd.is_(None),
                    ),
                    Integer,
                )
            ).label("unknown_usage_calls"),
            func.sum(
                func.cast(
                    and_(
                        LLMUsageLog.job_id.is_not(None),
                        LLMUsageLog.physical_call_id.is_(None),
                    ),
                    Integer,
                )
            ).label("legacy_unlinked_calls"),
        )
        .filter(LLMUsageLog.created_at >= cutoff)
        .group_by(LLMUsageLog.provider)
        .all()
    )

    providers = {}
    total_cost = 0.0
    total_calls = 0
    unknown_cost_calls = 0
    unknown_usage_calls = 0
    legacy_unlinked_calls = 0
    estimated_usage_calls = 0
    unknown_basis_calls = 0

    for row in rows:
        providers[row.provider] = {
            "calls": row.calls,
            "estimated_usage_calls": int(row.estimated_usage_calls or 0),
            "unknown_basis_calls": int(row.unknown_basis_calls or 0),
            "total_tokens": row.total_tokens or 0,
            "total_cost_usd": round(float(row.total_cost or 0), 4),
            "avg_latency_ms": round(float(row.avg_latency or 0)),
            "failures": row.failures or 0,
            "cost_is_partial": bool(row.unknown_cost_calls),
            "ledger_coverage_incomplete": bool(row.legacy_unlinked_calls),
            "unknown_usage_calls": int(row.unknown_usage_calls or 0),
            "legacy_unlinked_calls": int(row.legacy_unlinked_calls or 0),
        }
        total_cost += float(row.total_cost or 0)
        total_calls += row.calls
        estimated_usage_calls += int(row.estimated_usage_calls or 0)
        unknown_basis_calls += int(row.unknown_basis_calls or 0)
        unknown_cost_calls += int(row.unknown_cost_calls or 0)
        unknown_usage_calls += int(row.unknown_usage_calls or 0)
        legacy_unlinked_calls += int(row.legacy_unlinked_calls or 0)

    return {
        "period_days": days,
        "total_calls": total_calls,
        "estimated_usage_calls": estimated_usage_calls,
        "unknown_basis_calls": unknown_basis_calls,
        "total_cost_usd": round(total_cost, 4),
        "cost_is_partial": unknown_cost_calls > 0,
        "ledger_coverage_incomplete": legacy_unlinked_calls > 0,
        "unknown_usage_calls": unknown_usage_calls,
        "legacy_unlinked_calls": legacy_unlinked_calls,
        "by_provider": providers,
    }


from sqlalchemy import Integer as SAInteger

Integer = SAInteger  # Fix for func.cast reference


# ─── ITEM 8: Pipeline Health Metrics ───


class PipelineHealthTracker:
    """In-memory pipeline health metrics. Thread-safe via simple counters.
    Can be scraped by /api/monitoring/health endpoint or Prometheus."""

    def __init__(self):
        self._counters = {
            "plans_generated": 0,
            "plans_fallback": 0,
            "plans_phase0": 0,
            "safety_ok": 0,
            "safety_restrict": 0,
            "safety_hard_restrict": 0,
            "fortress_pass": 0,
            "fortress_fail": 0,
            "fortress_503_prevented": 0,
            "exercises_total": 0,
            "exercises_phase0": 0,
            "auto_deliver_blocked": 0,
            "llm_calls": 0,
            "llm_failures": 0,
        }

    def record_plan(
        self,
        safety_verdict: str = "OK",
        is_fallback: bool = False,
        is_phase0: bool = False,
        exercise_count: int = 0,
    ):
        self._counters["plans_generated"] += 1
        if is_fallback:
            self._counters["plans_fallback"] += 1
        if is_phase0:
            self._counters["plans_phase0"] += 1
        self._counters["exercises_total"] += exercise_count

        sv = (safety_verdict or "OK").upper()
        if sv == "HARD_RESTRICT":
            self._counters["safety_hard_restrict"] += 1
        elif sv in ("RESTRICT", "FALLBACK"):
            self._counters["safety_restrict"] += 1
        else:
            self._counters["safety_ok"] += 1

    def record_fortress(self, passed: bool, prevented_503: bool = False):
        if passed:
            self._counters["fortress_pass"] += 1
        else:
            self._counters["fortress_fail"] += 1
        if prevented_503:
            self._counters["fortress_503_prevented"] += 1

    def record_auto_deliver_blocked(self):
        self._counters["auto_deliver_blocked"] += 1

    def record_llm_call(self, success: bool):
        self._counters["llm_calls"] += 1
        if not success:
            self._counters["llm_failures"] += 1

    def get_metrics(self) -> dict:
        total = self._counters["plans_generated"]
        return {
            **self._counters,
            "plan_success_rate": round(
                (total - self._counters["plans_fallback"]) / max(total, 1) * 100, 1
            ),
            "fortress_pass_rate": round(
                self._counters["fortress_pass"]
                / max(self._counters["fortress_pass"] + self._counters["fortress_fail"], 1)
                * 100,
                1,
            ),
            "llm_success_rate": round(
                (self._counters["llm_calls"] - self._counters["llm_failures"])
                / max(self._counters["llm_calls"], 1)
                * 100,
                1,
            ),
        }


# Singleton instance
pipeline_health = PipelineHealthTracker()
