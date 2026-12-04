"""
Monitoring API - Cost tracking, provider health, system stats.
"""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import require_role, require_admin
from app.services.monitoring import get_cost_summary
from app.services.sms_async import get_queue_stats
from app.services.llm_router import get_llm_router

from app.schemas.responses import (
    GenericEndpointResponse,
    HealthCheckResponse,
)


router = APIRouter()


# ---------------------------------------------------------------------------
# SMS monitoring schema
# ---------------------------------------------------------------------------
class SMSQueueStatsResponse(BaseModel):
    """SMS queue health stats.

    HIPAA NOTE: No phone numbers or PHI are included in this response.
    """

    queued: int
    processing: int
    sent: int
    failed: int
    dead_letter: int
    sent_today: int
    redis_queue_depth: int


@router.get("/costs", response_model=GenericEndpointResponse)
def get_costs(
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Get LLM cost summary for the last N days (admin only)."""
    return get_cost_summary(db, days)


@router.get("/providers", response_model=GenericEndpointResponse)
def get_provider_status(
    current_user=Depends(require_role("admin")),
):
    """Get LLM provider health and circuit breaker status (admin only)."""
    # PLAN_CHAIN_MARKER_monitoring
    from app.features.plan_generation.infrastructure.llm_factory import (
        get_plan_chain_status,
    )

    router = get_llm_router()
    stats = dict(router.stats)
    # Surface the plan-generation chain's own circuit breakers alongside the
    # shared router stats, so this endpoint reflects the path plan generation
    # actually uses (previously invisible here).
    try:
        stats["plan_generation_chain"] = get_plan_chain_status()
    except Exception:
        stats["plan_generation_chain"] = {"error": "plan_chain_status_failed"}
    return stats


@router.get("/health", response_model=HealthCheckResponse)
def health_check(
    current_user=Depends(require_admin()),
) -> dict:
    """Monitoring health check with provider count (admin only).

    NOTE: Admin-gated because providers_available count is considered
    sensitive internal infrastructure detail and must not leak to anonymous callers.
    For unauthenticated liveness checks use the root /health endpoint.
    """
    router = get_llm_router()
    return {
        "status": "ok",
        "providers_available": len(router.available_providers),
    }


@router.get("/sms", response_model=SMSQueueStatsResponse)
def get_sms_stats(
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """Get SMS queue health stats (admin only).

    HIPAA NOTE: Phone numbers are never included in this response.
    Returns counts per status, today's sent total, and Redis queue depth.
    """
    return get_queue_stats(db)


@router.get("/plan-generation", response_model=GenericEndpointResponse)
def get_plan_generation_stats(
    current_user=Depends(require_admin()),
) -> dict:
    """Get plan generation pipeline statistics (admin only).

    Returns metrics on:
    - Request success rate
    - Average generation duration
    - Evidence cache hit rate
    - PubMed queries and PMID collection
    """
    from app.services.rehab.plan_generation_monitoring import get_monitoring

    monitoring = get_monitoring()
    stats = monitoring.get_stats_summary()

    return {
        "status": "ok",
        "metrics": stats
        if stats
        else {
            "total_requests": 0,
            "successful": 0,
            "failed": 0,
            "success_rate": 0,
            "avg_duration_s": 0,
            "evidence_cache_hit_rate": 0,
            "total_pubmed_queries": 0,
            "total_vector_searches": 0,
            "total_pmids_collected": 0,
        },
    }
