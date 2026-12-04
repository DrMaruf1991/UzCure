"""One alertable line for an operator, never a doctor-facing failure.

NEVER-FAIL (owner 2026-10-04): a configuration gap, a service fault or a
security stop is the operator's to repair. The doctor's generation is held
queued or delivered as a draft; the operator learns of it here. One stable
prefix (`plan_generation_operator_alert`) at ERROR level is what log alerting
keys on. Fields are codes, counts and ids only: never case text, never a
name, never exception prose (which can echo either).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("app.features.plan_generation.operator_alert")

ALERT_PREFIX = "plan_generation_operator_alert"

# The alert codes this engine raises. A code outside this set is refused, so an
# alert can never carry free text where a code belongs.
ALERT_CODES = frozenset(
    {
        # admission (NEVER-FAIL e1, e2): accepted and queued over the bound
        "GENERATION_QUEUE_OVER_CAPACITY",
        "GENERATION_CAPACITY_NOT_CONFIGURED",
        # RC-5: a clinic's 24-hour generation spend reached its daily budget;
        # accepted, and the clinic's administrators are notified
        "GENERATION_DAILY_BUDGET_REACHED",
        # configuration (e3, e7, e11): accepted and held queued
        "CLINICAL_POLICY_NOT_APPROVED",
        "PROVIDER_DISPATCH_NOT_PERMITTED",
        # e8: the paid-request gate is closed in this process; claims are held
        "REAL_API_GATE_CLOSED",
        # a generation delivered as a draft because the service failed (d3, d24)
        "GENERATION_SERVICE_FAULT",
        # a patient-context snapshot refused as another owner's or altered
        # (d32): the snapshot is left out, the generation goes on without it
        "TENANCY_VIOLATION",
        # a generation waiting queued for an operator's repair (d28, d29, e5,
        # e6, e7, e10, e12): the field `cause` names the job's code, `wait` the
        # consecutive waits (jobs/ai_service_wait.OPERATOR_HOLD_CODES)
        "GENERATION_HELD_FOR_OPERATOR",
        # registry meaning-based search not running, or not over every row
        # (no model, provider down, missing or stale vectors) (SILENT-1)
        "REGISTRY_SEMANTIC_SEARCH_DEGRADED",
        # reviewed offerable library videos without a resolvable managed object
        # (infrastructure/library_media.library_media_readiness, root V1): the
        # videos exist and are reviewed, but no plan can bind them
        "LIBRARY_MEDIA_UNRESOLVABLE",
        # an external evidence source was refused (permission_required),
        # unreachable or late for a generation: the plan was generated without
        # it, with an acknowledged evidence gap (application/evidence_gaps);
        # the refusal's codes name the grant to repair
        "EXTERNAL_EVIDENCE_DEGRADED",
        # a source's grant refused a use the run cannot do without (not
        # external evidence): delivered as a draft at once, never waited out
        "SOURCE_PERMISSION_REFUSED",
        # OWNER CONTRACT (2026-10-10): a non-transient cause stopped the job
        # immediately (ai_service_wait.STOP_IMMEDIATELY_ALERTS); each names
        # what the operator must fix
        "PROVIDER_CREDIT_EXHAUSTED",
        "PROVIDER_AUTH_FAILED",
        "PROVIDER_MODEL_INVALID",
        "PROVIDER_NOT_CONFIGURED",
        "SOURCE_PERMISSION_REQUIRED",
    }
)

_SAFE_VALUE_TYPES = (int, float, bool, type(None))


def _code_like(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= 80 and all(
        ch.isalnum() or ch in "_:-./" for ch in value
    )


def operator_alert(code: str, **fields: Any) -> str:
    """Log one alert; return the line written (tests read it).

    Values must be numbers, booleans, None or short code-like strings
    (letters, digits, `_:-./`), or a short tuple of them; anything else is replaced by its type name.
    """
    if code not in ALERT_CODES:
        raise ValueError(f"unknown operator alert code {code!r}")
    parts = [f"code={code}"]
    for key in sorted(fields):
        value = fields[key]
        if isinstance(value, _SAFE_VALUE_TYPES):
            shown = str(value)
        elif _code_like(value):
            shown = value
        elif isinstance(value, tuple) and len(value) <= 8 and all(_code_like(v) for v in value):
            # A short tuple of codes (a refused authority's reasons).
            shown = ",".join(value) if value else "-"
        else:
            shown = f"<{type(value).__name__}>"
        parts.append(f"{key}={shown}")
    line = f"{ALERT_PREFIX} " + " ".join(parts)
    logger.error(line)
    return line
