from datetime import date, datetime, timezone
from typing import Tuple

from app.domain.plan.lifecycle import (
    ACTIVE_STATUSES,
    HIGH_RISK_LEVELS,
    PENDING_STATUSES,
    PlanStatus,
    RiskLevel,
    SafetyVerdict,
)
from app.models.rehab_plan import RehabPlan

_ACTIVE_PLAN_STATUSES = {s.value for s in ACTIVE_STATUSES}
_PENDING_PLAN_STATUSES = {s.value for s in PENDING_STATUSES}
_APPROVAL_PENDING_STATUSES = {s.value for s in PENDING_STATUSES}  # alias

_COMPLETED_TASK_STATUS = "completed"

_REVENUE_PER_ACTIVE_PATIENT_MONTH_UZS = 350_000.0
_REVENUE_PER_COMPLETED_TASK_UZS = 10_000.0
_REVENUE_PER_APPROVED_PLAN_UZS = 120_000.0

_HIGH_RISK_VALUES = {r.value for r in HIGH_RISK_LEVELS}


def _plan_safety_bucket(plan: RehabPlan) -> Tuple[str, str]:
    """UI severity bucket for the doctor monitoring page.

    Returns (bucket, display_label). HARD_RESTRICT is routed to `restricted`,
    not `blocked` — the platform serves vetted clinicians on pre-screened
    patients, so a fortress hit triggers a doctor-review flag, not a hard
    deny.
    """
    status_raw = plan.status or ""
    verdict_raw = plan.safety_verdict or ""
    risk_raw = plan.risk_level or ""

    try:
        status = PlanStatus(status_raw) if status_raw else None
    except ValueError:
        status = None
    try:
        verdict = SafetyVerdict(verdict_raw) if verdict_raw else None
    except ValueError:
        verdict = None
    try:
        risk = RiskLevel(risk_raw) if risk_raw else None
    except ValueError:
        risk = None

    if status in {PlanStatus.BLOCKED, PlanStatus.REJECTED}:
        return "blocked", "Blocked"
    if status in PENDING_STATUSES:
        return "pending", "Pending"
    if verdict in {SafetyVerdict.RESTRICT, SafetyVerdict.HARD_RESTRICT} or (
        risk is not None and risk in HIGH_RISK_LEVELS
    ):
        return "restricted", "Restricted"
    return "safe", "Safe"


def _humanize_relative_time(last_activity_at: datetime | None) -> str:
    if not last_activity_at:
        return "N/A"

    now = datetime.now(timezone.utc)
    if last_activity_at.tzinfo is None:
        last_activity_at = last_activity_at.replace(tzinfo=timezone.utc)

    delta = now - last_activity_at
    seconds = max(int(delta.total_seconds()), 0)
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        minutes = seconds // 60
        return f"{minutes} min ago"
    if seconds < 86400:
        hours = seconds // 3600
        unit = "hour" if hours == 1 else "hours"
        return f"{hours} {unit} ago"
    days = seconds // 86400
    unit = "day" if days == 1 else "days"
    return f"{days} {unit} ago"


def _normalize_registry_plan_status(plan_status: str | None) -> str:
    status = (plan_status or "").lower()
    if status in _ACTIVE_PLAN_STATUSES:
        return "active"
    if status in {"completed", "expired"}:
        return "completed"
    return "pending"


def _parse_confidence_percent(value: str | None) -> float | None:
    if value is None:
        return None
    normalized = value.strip().replace("%", "")
    if not normalized:
        return None
    try:
        number = float(normalized)
    except ValueError:
        return None
    if 0.0 <= number <= 1.0:
        return round(number * 100.0, 1)
    return round(number, 1)


def _completion_rate(total: int, completed: int) -> float:
    if total <= 0:
        return 0.0
    return round((completed / total) * 100.0, 1)


def _add_months(base_month_start: date, delta_months: int) -> date:
    month_index = (base_month_start.year * 12 + (base_month_start.month - 1)) + delta_months
    year = month_index // 12
    month = month_index % 12 + 1
    return date(year, month, 1)


def _month_key(value: date) -> str:
    return f"{value.year:04d}-{value.month:02d}"
