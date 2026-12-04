# -*- coding: utf-8 -*-
"""
Pipeline Health Dashboard API (P2-02 / GAP-16)
================================================
Endpoints for monitoring pipeline health, per-layer metrics,
degradation alerts, and recent plan generation statistics.

Endpoints:
  GET /pipeline-health/dashboard    — Full dashboard (aggregates + alerts)
  GET /pipeline-health/metrics      — Raw per-plan metrics (last N)
  GET /pipeline-health/alerts       — Active degradation alerts
  GET /pipeline-health/thresholds   — Current alert thresholds
"""

import logging
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import get_current_user
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/pipeline-health", tags=["Pipeline Health Dashboard"])


@router.get("/dashboard")
def get_dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Full pipeline health dashboard: aggregates, alerts, and overall health status."""
    from app.services.rehab.pipeline_health_service import PipelineMetricsStore

    store = PipelineMetricsStore()
    return store.get_dashboard(db=db)


@router.get("/metrics")
def get_metrics(
    last_n: int = Query(50, ge=1, le=1000, description="Number of recent plans to return"),
    current_user: User = Depends(get_current_user),
):
    """Raw per-plan pipeline metrics for detailed analysis."""
    from app.services.rehab.pipeline_health_service import PipelineMetricsStore

    store = PipelineMetricsStore()
    plans = store.get_raw_metrics(last_n)
    return {
        "count": len(plans),
        "requested": last_n,
        "plans": plans,
    }


@router.get("/aggregates")
def get_aggregates(
    window: int = Query(100, ge=10, le=1000, description="Rolling window size"),
    current_user: User = Depends(get_current_user),
):
    """Computed rolling aggregates over last N plans."""
    from app.services.rehab.pipeline_health_service import PipelineMetricsStore

    store = PipelineMetricsStore()
    return store.get_aggregates(window)


@router.get("/alerts")
def get_alerts(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Active degradation alerts based on threshold breaches."""
    from app.services.rehab.pipeline_health_service import PipelineMetricsStore

    store = PipelineMetricsStore()
    alerts = store.check_degradation(db=db)
    return {
        "alert_count": len(alerts),
        "alerts": alerts,
    }


@router.get("/thresholds")
def get_thresholds(
    current_user: User = Depends(get_current_user),
):
    """Current degradation alert thresholds."""
    from app.services.rehab.pipeline_health_service import THRESHOLDS

    return {"thresholds": THRESHOLDS}
