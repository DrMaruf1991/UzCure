"""
Shared utility for normalizing rehab plan response structure.

The AI engine returns phases nested inside rehabilitation_plan.
This normalizer lifts phases to top level and ensures all required
UI fields (focus, duration_weeks, exercises, clinical_goals) are present.
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def _normalize_phase(phase: dict) -> dict:
    """Ensure a single phase has all fields the frontend expects."""
    p = dict(phase)

    # Guarantee duration_weeks (convert from days if needed)
    if "duration_weeks" not in p or p["duration_weeks"] is None:
        days = p.get("expected_duration_days") or p.get("duration_days")
        p["duration_weeks"] = max(1, round((days or 14) / 7))

    # Guarantee focus field
    if not p.get("focus"):
        p["focus"] = (
            p.get("phase_name") or p.get("title") or f"Phase {p.get('phase_number', '')}"
        ).strip() or "Rehabilitation Phase"

    # Guarantee exercises is a list
    if not isinstance(p.get("exercises"), list):
        p["exercises"] = []

    # Guarantee clinical_goals is a list
    if not isinstance(p.get("clinical_goals"), list):
        p["clinical_goals"] = []

    return p


def extract_phases_from_plan(raw: dict) -> list[dict]:
    """Extract and normalize phases from wherever they live in the plan dict.

    Checks in priority order:
    1. Top-level "phases" key
    2. rehabilitation_plan.phases
    """
    # 1. Top-level phases (LLM sometimes omits the rehabilitation_plan wrapper)
    phases = raw.get("phases")
    if isinstance(phases, list) and phases:
        return [_normalize_phase(p) for p in phases if isinstance(p, dict)]

    # 2. Nested under rehabilitation_plan
    rp = raw.get("rehabilitation_plan")
    if isinstance(rp, dict):
        phases = rp.get("phases")
        if isinstance(phases, list) and phases:
            return [_normalize_phase(p) for p in phases if isinstance(p, dict)]

    return []


def normalize_ai_plan_response(raw: Any) -> dict:
    """Normalize ai_raw_response / plan dict into a flat structure for the UI.

    The frontend (GeneratedPlanSuccessResponse) expects:
    - plan.phases at top level
    - plan.diagnosis, plan.total_phases, plan.duration_weeks at top level
    - All fields from rehabilitation_plan hoisted to root

    This function is idempotent — safe to call multiple times.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            logger.warning("[PlanNormalizer] Failed to parse raw plan JSON string")
            return {}

    if not isinstance(raw, dict):
        return {}

    result = dict(raw)

    # Lift rehabilitation_plan fields to top level (without overwriting existing)
    rp = raw.get("rehabilitation_plan")
    if isinstance(rp, dict):
        for key, val in rp.items():
            if key != "phases" and key not in result:
                result[key] = val

    # Always ensure phases at top level, normalized
    result["phases"] = extract_phases_from_plan(raw)

    # Ensure total_phases is consistent with actual phase count
    if result["phases"] and not result.get("total_phases"):
        result["total_phases"] = len(result["phases"])

    return result
