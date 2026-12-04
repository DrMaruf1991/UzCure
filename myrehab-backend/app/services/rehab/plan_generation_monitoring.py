"""
Plan Generation Monitoring Service
===================================
Tracks plan generation pipeline metrics:
- Generation latency (total, by stage)
- Safety gate verdicts
- Evidence cache hit rate
- Tool use rounds
- LLM token usage
"""

import time
import logging
from dataclasses import dataclass, field
from typing import Dict, Optional
from datetime import datetime, timezone
from contextlib import contextmanager

logger = logging.getLogger(__name__)


@dataclass
class PlanGenerationMetrics:
    """Aggregated plan generation metrics for a single request."""

    request_id: str
    start_time: float = field(default_factory=time.time)

    # Timing (seconds)
    total_duration: float = 0.0
    normalization_duration: float = 0.0
    safety_gate_duration: float = 0.0
    stratification_duration: float = 0.0
    evidence_duration: float = 0.0
    engine_duration: float = 0.0
    fortress_duration: float = 0.0

    # Safety
    safety_verdict: str = "OK"
    safety_triggered_rules: int = 0
    safety_version: str = "1.0"

    # Evidence
    evidence_cache_hits: int = 0
    evidence_cache_misses: int = 0
    evidence_pubmed_queries: int = 0
    evidence_vector_searches: int = 0
    evidence_total_pmids: int = 0

    # Tool use
    tool_rounds: int = 0
    tool_max_rounds: int = 0

    # LLM usage
    input_tokens: int = 0
    output_tokens: int = 0

    # Validator v2 shadow
    validator_v2_enabled: bool = False
    validator_v2_phase1_passed: Optional[bool] = None
    validator_v2_phase2_matches_live: Optional[bool] = None
    validator_v2_parity_diff_count: int = 0

    # Status
    status: str = "pending"  # pending, success, partial, failed
    error_code: Optional[str] = None
    error_message: Optional[str] = None

    def to_dict(self) -> Dict:
        """Serialize to dictionary for logging/storage."""
        return {
            "request_id": self.request_id,
            "timestamp": datetime.fromtimestamp(self.start_time, tz=timezone.utc).isoformat(),
            "total_duration_s": round(self.total_duration, 2),
            "stages": {
                "normalization_s": round(self.normalization_duration, 2),
                "safety_gate_s": round(self.safety_gate_duration, 2),
                "stratification_s": round(self.stratification_duration, 2),
                "evidence_s": round(self.evidence_duration, 2),
                "engine_s": round(self.engine_duration, 2),
                "fortress_s": round(self.fortress_duration, 2),
            },
            "safety": {
                "verdict": self.safety_verdict,
                "triggered_rules": self.safety_triggered_rules,
                "version": self.safety_version,
            },
            "evidence": {
                "cache_hit_rate": round(
                    self.evidence_cache_hits
                    / max(1, self.evidence_cache_hits + self.evidence_cache_misses),
                    2,
                ),
                "cache_hits": self.evidence_cache_hits,
                "cache_misses": self.evidence_cache_misses,
                "pubmed_queries": self.evidence_pubmed_queries,
                "vector_searches": self.evidence_vector_searches,
                "total_pmids_collected": self.evidence_total_pmids,
            },
            "tool_use": {
                "rounds": self.tool_rounds,
                "max_rounds": self.tool_max_rounds,
            },
            "llm_usage": {
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "total_tokens": self.input_tokens + self.output_tokens,
            },
            "validator_v2": {
                "enabled": self.validator_v2_enabled,
                "phase1_passed": self.validator_v2_phase1_passed,
                "phase2_matches_live": self.validator_v2_phase2_matches_live,
                "parity_diff_count": self.validator_v2_parity_diff_count,
            },
            "status": self.status,
            "error": {
                "code": self.error_code,
                "message": self.error_message,
            }
            if self.error_code
            else None,
        }

    def log_summary(self) -> None:
        """Log a summary of metrics."""
        cache_rate = round(
            self.evidence_cache_hits
            / max(1, self.evidence_cache_hits + self.evidence_cache_misses),
            2,
        )
        logger.info(
            f"[PlanGen Metrics] {self.status} | "
            f"total={self.total_duration:.2f}s | "
            f"safety={self.safety_verdict} | "
            f"evidence_cache_hit_rate={cache_rate} | "
            f"tool_rounds={self.tool_rounds}/{self.tool_max_rounds} | "
            f"tokens={self.input_tokens + self.output_tokens} | "
            f"validator_v2={'on' if self.validator_v2_enabled else 'off'}"
        )


class PlanGenerationMonitoring:
    """Monitoring service for plan generation pipeline."""

    def __init__(self):
        self._metrics_store: Dict[str, PlanGenerationMetrics] = {}
        self._stage_timers: Dict[str, float] = {}

    def create_metrics(self, request_id: str) -> PlanGenerationMetrics:
        """Create a new metrics tracker for a request."""
        metrics = PlanGenerationMetrics(request_id=request_id)
        self._metrics_store[request_id] = metrics
        return metrics

    def get_metrics(self, request_id: str) -> Optional[PlanGenerationMetrics]:
        """Retrieve metrics for a request."""
        return self._metrics_store.get(request_id)

    @contextmanager
    def stage_timer(self, request_id: str, stage_name: str):
        """Context manager for timing a pipeline stage."""
        start = time.time()
        try:
            yield
        finally:
            duration = time.time() - start
            metrics = self.get_metrics(request_id)
            if metrics:
                stage_attr = f"{stage_name}_duration"
                if hasattr(metrics, stage_attr):
                    setattr(metrics, stage_attr, duration)
                logger.debug(f"[Timing] {stage_name}={duration:.2f}s")

    def record_safety_verdict(
        self, request_id: str, verdict: str, triggered_rules: int, version: str = "2.0"
    ) -> None:
        """Record safety gate verdict."""
        metrics = self.get_metrics(request_id)
        if metrics:
            metrics.safety_verdict = verdict
            metrics.safety_triggered_rules = triggered_rules
            metrics.safety_version = version

    def record_evidence_stats(
        self,
        request_id: str,
        cache_hits: int = 0,
        cache_misses: int = 0,
        pubmed_queries: int = 0,
        vector_searches: int = 0,
        total_pmids: int = 0,
    ) -> None:
        """Record evidence retrieval statistics."""
        metrics = self.get_metrics(request_id)
        if metrics:
            metrics.evidence_cache_hits += cache_hits
            metrics.evidence_cache_misses += cache_misses
            metrics.evidence_pubmed_queries += pubmed_queries
            metrics.evidence_vector_searches += vector_searches
            metrics.evidence_total_pmids = total_pmids

    def record_tool_use(self, request_id: str, rounds: int, max_rounds: int) -> None:
        """Record tool use statistics."""
        metrics = self.get_metrics(request_id)
        if metrics:
            metrics.tool_rounds = rounds
            metrics.tool_max_rounds = max_rounds

    def record_llm_usage(self, request_id: str, input_tokens: int, output_tokens: int) -> None:
        """Record LLM token usage."""
        metrics = self.get_metrics(request_id)
        if metrics:
            metrics.input_tokens = input_tokens
            metrics.output_tokens = output_tokens

    def record_validator_v2(
        self,
        request_id: str,
        *,
        enabled: bool,
        phase1_passed: Optional[bool] = None,
        phase2_matches_live: Optional[bool] = None,
        parity_diff_count: int = 0,
    ) -> None:
        """Record validator v2 shadow-mode parity metrics."""
        metrics = self.get_metrics(request_id)
        if metrics:
            metrics.validator_v2_enabled = enabled
            metrics.validator_v2_phase1_passed = phase1_passed
            metrics.validator_v2_phase2_matches_live = phase2_matches_live
            metrics.validator_v2_parity_diff_count = parity_diff_count

    def record_completion(
        self,
        request_id: str,
        status: str,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> PlanGenerationMetrics:
        """Record completion and finalize metrics."""
        metrics = self.get_metrics(request_id)
        if metrics:
            metrics.total_duration = time.time() - metrics.start_time
            metrics.status = status
            metrics.error_code = error_code
            metrics.error_message = error_message
            metrics.log_summary()
            return metrics
        return None

    def get_stats_summary(self) -> Dict:
        """Get summary statistics across all requests."""
        if not self._metrics_store:
            return {}

        metrics_list = list(self._metrics_store.values())
        successful = [m for m in metrics_list if m.status == "success"]
        failed = [m for m in metrics_list if m.status == "failed"]

        total_duration = sum(m.total_duration for m in successful)
        total_cache_hits = sum(m.evidence_cache_hits for m in metrics_list)
        total_cache_misses = sum(m.evidence_cache_misses for m in metrics_list)
        total_cache_rate = round(
            total_cache_hits / max(1, total_cache_hits + total_cache_misses), 2
        )

        return {
            "total_requests": len(metrics_list),
            "successful": len(successful),
            "failed": len(failed),
            "success_rate": round(len(successful) / len(metrics_list), 2) if metrics_list else 0,
            "avg_duration_s": round(total_duration / len(successful), 2) if successful else 0,
            "evidence_cache_hit_rate": total_cache_rate,
            "total_pubmed_queries": sum(m.evidence_pubmed_queries for m in metrics_list),
            "total_vector_searches": sum(m.evidence_vector_searches for m in metrics_list),
            "total_pmids_collected": sum(m.evidence_total_pmids for m in metrics_list),
        }


# Global monitoring instance
_monitoring_instance = None


def get_monitoring() -> PlanGenerationMonitoring:
    """Get or create the global monitoring instance."""
    global _monitoring_instance
    if _monitoring_instance is None:
        _monitoring_instance = PlanGenerationMonitoring()
    return _monitoring_instance
