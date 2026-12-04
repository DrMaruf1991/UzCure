"""P3 #16: Daily LLM cost-budget alert.

Sums the last 24 hours of recorded paid LLM calls and logs a warning if the
spend is >= DAILY_COST_BUDGET_USD. Runs daily via scheduler.

EVERY RECORDED PAID CALL, EACH COUNTED ONCE (audit A7, 2026-10-01). This job
read only `llm_usage_logs`, a copy the worker writes when a job ends. Host
evaluation runs that day spent $65.45 that reached no table, and the alert saw
$34 of about $99. Plan-generation requests are now counted from their
write-ahead ledger, `plan_generation_calls`: the row every one of them must
have before it is sent, whether a claimed job or an evaluation run
(`call_ledger.begin_evaluation`) made it, and whether or not its usage copy was
ever written. Every other LLM call (subtasks, embeddings, preflights) is
counted from `llm_usage_logs` rows that carry no physical call id; a usage row
that does carry one is the copy of a ledger row already counted. A request
whose bill is not known yet (pending) is counted as a call and stated as
unknown, so the total reads as the floor it is.

Out-of-band Telegram delivery removed; admin observability handled via logs +
super-admin AI metrics dashboard. Failure to log is non-fatal.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

from sqlalchemy import func, inspect, text

from app.core.db_thread import off_the_loop
from app.db.database import SessionLocal
from app.features.plan_generation.application.call_ledger import EVALUATION_LEDGER_PREFIX
from app.models.llm_usage_log import LLMUsageLog
from app.models.plan_generation_call import PlanGenerationCall

logger = logging.getLogger(__name__)

# Where a day's spend was recorded, in the order the alert reports it.
SOURCES = ("plan_generation_jobs", "evaluations", "other_llm_usage", "retrieval_embeddings")

# EVERY PAID EMBEDDING REQUEST TOO (T, 2026-10-08). The engine reserves each
# embedding request in its own write-ahead ledger, `retrieval_embedding_calls`,
# kept apart from `plan_generation_calls` so an embedding never takes one of a
# generation's physical-call slots; it writes no `llm_usage_logs` copy. Read
# here by name: the table belongs to the engine overlay, and a host build
# without it must say the ledger was unreadable rather than count it as $0.
EMBEDDING_LEDGER = "retrieval_embedding_calls"


def _ledger_spend(db, cutoff: datetime, *, evaluations: bool):
    """Per provider: cost, requests and requests with a known cost, from the ledger."""
    run = PlanGenerationCall.job_id.startswith(EVALUATION_LEDGER_PREFIX)
    return (
        db.query(
            PlanGenerationCall.provider,
            func.sum(PlanGenerationCall.estimated_cost_usd),
            func.count(PlanGenerationCall.id),
            func.count(PlanGenerationCall.estimated_cost_usd),
        )
        .filter(
            PlanGenerationCall.started_at >= cutoff,
            # Measured locally and refused before dispatch: never a request.
            PlanGenerationCall.outcome != "context_overflow",
            run if evaluations else ~run,
        )
        .group_by(PlanGenerationCall.provider)
        .all()
    )


def _unledgered_usage_spend(db, cutoff: datetime):
    """Per provider: LLM calls outside plan generation, which have no ledger row."""
    return (
        db.query(
            LLMUsageLog.provider,
            func.sum(LLMUsageLog.estimated_cost_usd),
            func.count(LLMUsageLog.id),
            func.count(LLMUsageLog.estimated_cost_usd),
        )
        .filter(LLMUsageLog.created_at >= cutoff, LLMUsageLog.physical_call_id.is_(None))
        .group_by(LLMUsageLog.provider)
        .all()
    )


def _embedding_spend(db, cutoff: datetime):
    """Per provider: paid embedding requests from their write-ahead ledger, or None if unreadable."""
    if not inspect(db.get_bind()).has_table(EMBEDDING_LEDGER):
        return None
    return db.execute(
        text(
            f"SELECT provider, sum(estimated_cost_usd), count(id), count(estimated_cost_usd) "
            f"FROM {EMBEDDING_LEDGER} WHERE started_at >= :cutoff GROUP BY provider"
        ),
        {"cutoff": cutoff},
    ).all()


def _aggregate_24h_cost(db) -> Dict[str, Any]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    spend = {
        "plan_generation_jobs": _ledger_spend(db, cutoff, evaluations=False),
        "evaluations": _ledger_spend(db, cutoff, evaluations=True),
        "other_llm_usage": _unledgered_usage_spend(db, cutoff),
        "retrieval_embeddings": _embedding_spend(db, cutoff),
    }
    summary: Dict[str, Any] = {
        "total_usd": 0.0,
        "total_calls": 0,
        "unknown_cost_calls": 0,
        "by_provider": {},
        "by_source": {},
        "unavailable_sources": [source for source in SOURCES if spend[source] is None],
    }
    by_provider: Dict[str, Dict[str, float]] = {}
    for source in SOURCES:
        if spend[source] is None:
            continue
        source_cost, source_calls = 0.0, 0
        for provider, total, calls, priced in spend[source]:
            total = float(total or 0.0)
            calls = int(calls or 0)
            source_cost += total
            source_calls += calls
            summary["unknown_cost_calls"] += calls - int(priced or 0)
            bucket = by_provider.setdefault(provider or "unknown", {"cost_usd": 0.0, "calls": 0})
            bucket["cost_usd"] += total
            bucket["calls"] += calls
        summary["by_source"][source] = {"cost_usd": round(source_cost, 4), "calls": source_calls}
        summary["total_usd"] += source_cost
        summary["total_calls"] += source_calls
    summary["by_provider"] = {
        provider: {"cost_usd": round(data["cost_usd"], 4), "calls": int(data["calls"])}
        for provider, data in by_provider.items()
    }
    summary["total_usd"] = round(summary["total_usd"], 4)
    return summary


@off_the_loop
def daily_cost_alert_job() -> None:
    """Run daily — aggregate 24h LLM cost, log warning if over budget."""
    from app.core.config import settings

    db = SessionLocal()
    try:
        summary = _aggregate_24h_cost(db)
    except Exception as e:
        logger.error(f"[CostAlert] Aggregation failed: {e}")
        db.close()
        return
    finally:
        try:
            db.close()
        except Exception:
            pass

    threshold = float(getattr(settings, "DAILY_COST_BUDGET_USD", 50.0))
    over_budget = summary["total_usd"] >= threshold
    sources = summary["by_source"]

    logger.info(
        f"[CostAlert] 24h cost=${summary['total_usd']:.2f} "
        f"calls={summary['total_calls']} threshold=${threshold:.2f} "
        f"over_budget={over_budget} "
        + " ".join(f"{source}=${sources[source]['cost_usd']:.2f}" for source in SOURCES if source in sources)
        + f" unknown_cost_calls={summary['unknown_cost_calls']}"
        + f" unavailable_sources={','.join(summary['unavailable_sources']) or 'none'}"
    )
    if summary["unavailable_sources"]:
        # The total is a floor: a paid ledger could not be read.
        logger.warning(
            "[CostAlert] spend ledger unreadable: %s; the 24h total is a floor",
            ",".join(summary["unavailable_sources"]),
        )

    if not over_budget:
        return

    lines = [
        f"[CostAlert] OVER BUDGET — 24h spend ${summary['total_usd']:.2f} "
        f"(threshold ${threshold:.2f}, calls {summary['total_calls']})",
    ]
    if summary["unknown_cost_calls"]:
        lines.append(
            f"  - {summary['unknown_cost_calls']} calls have no reported cost yet; "
            "the spend is at least this"
        )
    for source in SOURCES:
        if source not in sources:
            lines.append(f"  - {source}: UNREADABLE (not counted; the total is a floor)")
            continue
        data = sources[source]
        lines.append(f"  - {source}: ${data['cost_usd']:.4f} ({data['calls']} calls)")
    for provider, data in sorted(summary["by_provider"].items()):
        lines.append(f"  - {provider}: ${data['cost_usd']:.4f} ({data['calls']} calls)")
    logger.warning("\n".join(lines))
