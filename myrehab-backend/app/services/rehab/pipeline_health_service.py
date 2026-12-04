# -*- coding: utf-8 -*-
"""
Pipeline Health Service (GAP-16 / P2-02)
==========================================
Collects per-layer metrics from plan generation pipeline,
computes rolling aggregates, and detects degradation patterns.

Metrics tracked per plan generation:
  - L0: Safety gate pass/fail + duration
  - L2: Drug resolution hit rate + duration
  - L3: Guideline cache hit/miss + duration
  - L3b: Vector search result count + similarity
  - L3c: PubMed articles found + grade + duration
  - L3c-MeSH: MeSH mapping success rate (P0-01)
  - L4: Exercise pool size + filtering stats
  - L4b: FITT-VP dosage computation success (P1-02)
  - LLM: Provider, model, tokens, latency, failover
  - Fortress: Overall score, stage pass rates, clamp count
  - Firewall: Hallucination count, plan firewall pass
  - P1-01: Clinical appropriateness score + missing domains
  - P1-03: Population filter stats

Architecture:
  - Thread-safe in-memory rolling window (last 1000 plans)
  - Aggregation on read (not write) for zero-overhead collection
  - Degradation detection via configurable thresholds
  - Alerts persisted to SystemHealthLog when thresholds breached

Evidence: NIST SP 800-53 SI-4 (Information System Monitoring),
  ISO 27001 A.12.4 (Logging and Monitoring)

Created: February 2026 (P2 Fix #2)
"""

import logging
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# ============================================================================
# DEGRADATION THRESHOLDS
# ============================================================================
# If rolling average crosses these, generate alert

THRESHOLDS = {
    "fortress_pass_rate": {"warn": 0.80, "critical": 0.60, "direction": "below"},
    "fortress_avg_score": {"warn": 70, "critical": 50, "direction": "below"},
    "evidence_found_rate": {"warn": 0.50, "critical": 0.20, "direction": "below"},
    "exercise_pool_avg_size": {"warn": 20, "critical": 5, "direction": "below"},
    "llm_avg_latency_ms": {"warn": 30000, "critical": 60000, "direction": "above"},
    "llm_error_rate": {"warn": 0.10, "critical": 0.25, "direction": "above"},
    "hallucination_rate": {"warn": 0.15, "critical": 0.30, "direction": "above"},
    "appropriateness_avg_score": {"warn": 60, "critical": 40, "direction": "below"},
    "pipeline_avg_duration_s": {"warn": 45, "critical": 90, "direction": "above"},
}


# ============================================================================
# METRICS STORE (singleton)
# ============================================================================


class PipelineMetricsStore:
    """Thread-safe rolling window of per-plan pipeline metrics."""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._plans: deque = deque(maxlen=1000)  # Rolling window
        self._write_lock = threading.Lock()
        self._alert_cooldowns: Dict[str, float] = {}  # metric -> last_alert_time
        self._initialized = True
        logger.info("[PipelineHealth] Metrics store initialized (window=1000)")

    def record_plan(self, metrics: Dict[str, Any]) -> None:
        """Record metrics from one plan generation."""
        metrics["_recorded_at"] = datetime.now(timezone.utc).isoformat()
        with self._write_lock:
            self._plans.append(metrics)

    def get_raw_metrics(self, last_n: int = 100) -> List[Dict]:
        """Get raw per-plan metrics (most recent N)."""
        with self._write_lock:
            items = list(self._plans)
        return items[-last_n:]

    def get_aggregates(self, window: int = 100) -> Dict[str, Any]:
        """Compute rolling aggregates over last N plans."""
        plans = self.get_raw_metrics(window)
        if not plans:
            return {"plans_in_window": 0, "status": "NO_DATA"}

        n = len(plans)
        agg = {"plans_in_window": n}

        # Helper: safe average
        def avg(key, default=0):
            vals = [p.get(key) for p in plans if p.get(key) is not None]
            return sum(vals) / len(vals) if vals else default

        def rate(key, default=0):
            vals = [p.get(key) for p in plans if p.get(key) is not None]
            return sum(1 for v in vals if v) / len(vals) if vals else default

        # Pipeline timing
        agg["pipeline_avg_duration_s"] = round(avg("pipeline_duration_s"), 2)
        agg["pipeline_p95_duration_s"] = round(
            sorted([p.get("pipeline_duration_s", 0) for p in plans])[int(n * 0.95)]
            if n > 5
            else avg("pipeline_duration_s"),
            2,
        )

        # LLM metrics
        agg["llm_avg_latency_ms"] = round(avg("llm_latency_ms"))
        agg["llm_avg_tokens"] = round(avg("llm_total_tokens"))
        agg["llm_error_rate"] = round(1 - rate("llm_success"), 3)
        agg["llm_failover_rate"] = round(rate("llm_failover_used"), 3)

        # Evidence layer
        agg["evidence_found_rate"] = round(rate("evidence_articles_found"), 3)
        agg["evidence_avg_articles"] = round(avg("evidence_article_count"), 1)
        agg["evidence_avg_grade"] = _mode_str(
            [p.get("evidence_grade") for p in plans if p.get("evidence_grade")]
        )
        agg["mesh_mapping_rate"] = round(rate("mesh_mapping_success"), 3)
        agg["guideline_cache_hit_rate"] = round(rate("guideline_cache_hit"), 3)

        # Exercise pool
        agg["exercise_pool_avg_size"] = round(avg("exercise_pool_size"), 1)
        agg["exercise_pool_empty_rate"] = round(rate("exercise_pool_empty"), 3)

        # Fortress / validation
        agg["fortress_pass_rate"] = round(rate("fortress_passed"), 3)
        agg["fortress_avg_score"] = round(avg("fortress_score"), 1)
        agg["fortress_avg_clamps"] = round(avg("fortress_clamp_count"), 2)

        # Hallucination / plan firewall
        agg["hallucination_rate"] = round(rate("hallucination_detected"), 3)
        agg["plan_firewall_pass_rate"] = round(rate("plan_firewall_passed"), 3)

        # Clinical appropriateness (P1-01)
        agg["appropriateness_avg_score"] = round(avg("appropriateness_score"), 1)
        agg["appropriateness_flagged_rate"] = round(rate("appropriateness_flagged"), 3)

        # Population filter (P1-03)
        agg["population_filter_rate"] = round(rate("population_articles_filtered"), 3)

        # FITT-VP dosage (P1-02)
        agg["dosage_guidance_rate"] = round(rate("dosage_guidance_applied"), 3)

        # Safety
        agg["safety_gate_block_rate"] = round(rate("safety_gate_blocked"), 3)
        agg["doctor_review_rate"] = round(rate("requires_doctor_review"), 3)

        return agg

    def check_degradation(self, db=None) -> List[Dict[str, Any]]:
        """Check aggregates against thresholds and generate alerts."""
        agg = self.get_aggregates()
        if agg.get("status") == "NO_DATA":
            return []

        alerts = []
        now = time.time()

        for metric, threshold in THRESHOLDS.items():
            value = agg.get(metric)
            if value is None:
                continue

            breached = False
            level = "NONE"

            if threshold["direction"] == "below":
                if value < threshold["critical"]:
                    breached = True
                    level = "CRITICAL"
                elif value < threshold["warn"]:
                    breached = True
                    level = "WARNING"
            else:  # above
                if value > threshold["critical"]:
                    breached = True
                    level = "CRITICAL"
                elif value > threshold["warn"]:
                    breached = True
                    level = "WARNING"

            if breached:
                # Cooldown: don't alert same metric more than once per 10 min
                last_alert = self._alert_cooldowns.get(metric, 0)
                if now - last_alert < 600:
                    continue

                alert = {
                    "metric": metric,
                    "level": level,
                    "current_value": value,
                    "threshold": threshold["critical"]
                    if level == "CRITICAL"
                    else threshold["warn"],
                    "direction": threshold["direction"],
                    "message": (
                        f"Pipeline metric '{metric}' is {level}: "
                        f"current={value}, threshold={threshold['critical'] if level == 'CRITICAL' else threshold['warn']}"
                    ),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                alerts.append(alert)
                self._alert_cooldowns[metric] = now

                # Persist to SystemHealthLog if DB available
                if db:
                    _persist_alert(db, alert)

        return alerts

    def get_dashboard(self, db=None) -> Dict[str, Any]:
        """Full dashboard: aggregates + alerts + recent trend."""
        agg = self.get_aggregates()
        alerts = self.check_degradation(db)

        # Determine overall health
        if any(a["level"] == "CRITICAL" for a in alerts):
            health = "CRITICAL"
        elif any(a["level"] == "WARNING" for a in alerts):
            health = "WARNING"
        elif agg.get("status") == "NO_DATA":
            health = "NO_DATA"
        else:
            health = "HEALTHY"

        return {
            "health": health,
            "aggregates": agg,
            "alerts": alerts,
            "alert_count": len(alerts),
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }


def _mode_str(values: List[Optional[str]]) -> str:
    """Most common string value."""
    filtered = [v for v in values if v]
    if not filtered:
        return "U"
    from collections import Counter

    return Counter(filtered).most_common(1)[0][0]


def _persist_alert(db, alert: Dict) -> None:
    """Persist degradation alert to SystemHealthLog."""
    try:
        from app.models.system_health_log import SystemHealthLog

        log = SystemHealthLog(
            event_type="PIPELINE_DEGRADATION",
            service=f"pipeline.{alert['metric']}",
            severity=alert["level"].lower(),
            details=alert,
        )
        db.add(log)
        db.commit()
        logger.warning(f"[PipelineHealth] Alert persisted: {alert['metric']} = {alert['level']}")
    except Exception as e:
        logger.error(f"[PipelineHealth] Failed to persist alert: {e}")
        try:
            db.rollback()
        except Exception:
            pass


# ============================================================================
# CONVENIENCE: record metrics from engine output
# ============================================================================


def record_plan_metrics(plan_output: Dict[str, Any], extra: Dict[str, Any] = None) -> None:
    """
    Extract and record pipeline metrics from a completed plan.
    Called at the end of claude_rehab_engine generate_plan().

    Args:
        plan_output: The final plan dict (with _metadata, _fortress_result, etc.)
        extra: Additional metrics not in plan_output (e.g., pipeline_duration_s)
    """
    store = PipelineMetricsStore()
    metadata = plan_output.get("_metadata", {})
    fortress = plan_output.get("_fortress_result", {})

    metrics = {
        # Pipeline timing
        "pipeline_duration_s": (extra or {}).get(
            "pipeline_duration_s", metadata.get("pipeline_duration_seconds")
        ),
        # LLM
        "llm_provider": metadata.get("provider"),
        "llm_model": metadata.get("model"),
        "llm_latency_ms": metadata.get("latency_ms"),
        "llm_total_tokens": metadata.get("total_tokens"),
        "llm_success": metadata.get("llm_success", True),
        "llm_failover_used": metadata.get("failover_used", False),
        # Evidence
        "evidence_articles_found": bool(plan_output.get("_pubmed_evidence")),
        "evidence_article_count": len(plan_output.get("_pubmed_evidence", []) or []),
        "evidence_grade": (plan_output.get("_pubmed_audit", {}) or {}).get("evidence_grade"),
        "mesh_mapping_success": bool(plan_output.get("_mesh_mapped")),
        "guideline_cache_hit": bool(plan_output.get("_guideline_cache_hit")),
        # Exercise pool
        "exercise_pool_size": (plan_output.get("_exercise_pool", {}) or {}).get(
            "total_available", 0
        ),
        "exercise_pool_empty": (plan_output.get("_exercise_pool", {}) or {}).get(
            "total_available", 0
        )
        == 0,
        # Fortress
        "fortress_passed": fortress.get("passed", False) if fortress else False,
        "fortress_score": fortress.get("confidence_score", 0) if fortress else 0,
        "fortress_clamp_count": len(fortress.get("exercises_clamped", []) or []) if fortress else 0,
        # Hallucination / firewall
        "hallucination_detected": bool(plan_output.get("_hallucination_violations")),
        "plan_firewall_passed": plan_output.get("_plan_firewall_passed", True),
        # Clinical appropriateness (P1-01)
        "appropriateness_score": (plan_output.get("_clinical_appropriateness", {}) or {}).get(
            "score"
        ),
        "appropriateness_flagged": (plan_output.get("_clinical_appropriateness", {}) or {}).get(
            "flagged", False
        ),
        # FITT-VP dosage (P1-02)
        "dosage_guidance_applied": bool(plan_output.get("_dosage_guidance")),
        # Population filter (P1-03)
        "population_articles_filtered": bool(
            (plan_output.get("_pubmed_audit", {}) or {}).get("pmids_population_filtered")
        ),
        # Safety
        "safety_gate_blocked": plan_output.get("_safety_gate_blocked", False),
        "requires_doctor_review": plan_output.get("requires_doctor_review", False),
        # Specialty
        "specialty": metadata.get("specialty"),
        "phase": metadata.get("stage"),
    }

    store.record_plan(metrics)
    logger.debug(
        f"[PipelineHealth] Recorded metrics for plan (pool={metrics.get('exercise_pool_size')})"
    )
