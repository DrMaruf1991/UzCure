"""THE VENDOR DECISION, STATED ONCE AND CARRIED EVERYWHERE.

PLAN_LLM_PROVIDER names the vendor the owner configured. When that vendor
cannot serve (its key, its models, or - measured 2026-10-16 - its structured
output grammar refusing the ASSESS and AUTHOR contracts), the factory may
serve the configured fallback instead (llm_factory._bootstrap_from_env). Until
this module the decision lived in one log line and an attribute on an
in-memory object: four staging jobs ran on OpenAI under PLAN_LLM_PROVIDER=
anthropic with nothing on the job row, the call ledger (`fallback_reason`
empty), the job read or the review screen saying so. That is the silent
fallback the generation charter forbids.

One record, four readers:
  * the factory builds it (`ProviderSelection`) and pins it on the leaf;
  * the worker writes it as a durable job event (`EVENT_TYPE`) before the
    first request of each attempt;
  * the call ledger stamps `fallback_reason` on every row of a substituted
    vendor (`substitution_reason`);
  * the job read serves it (`latest_selection`) and the job self-check holds
    a substitution without a stated reason as a violation (`check_selection`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

EVENT_TYPE = "provider_selected"

PRIMARY_AVAILABLE = "primary_available"
# Kept in the vocabulary for records written before the schema-guided mode
# (anthropic_provider.SCHEMA_GUIDED_JSON): a contract the grammar cannot take
# no longer makes the vendor ineligible, so the factory never writes it now.
PRIMARY_SCHEMA_INELIGIBLE = "primary_schema_ineligible"
PRIMARY_MODELS_UNAVAILABLE = "primary_models_unavailable"
REASONS: tuple[str, ...] = (PRIMARY_AVAILABLE, PRIMARY_SCHEMA_INELIGIBLE, PRIMARY_MODELS_UNAVAILABLE)


@dataclass(frozen=True)
class ProviderSelection:
    configured: str
    effective: str
    reason: str
    # Stage -> the adapter's own reasons the stage contract cannot ride the
    # vendor's constrained decoding (anthropic_provider.claude_wire_problems).
    # With the vendor serving, these are the stages it serves schema-guided.
    stage_problems: dict[str, list[str]] = field(default_factory=dict)
    decided_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def substituted(self) -> bool:
        return self.effective != self.configured

    def as_dict(self) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "effective": self.effective,
            "reason": self.reason,
            "substituted": self.substituted,
            "stage_problems": {stage: list(problems) for stage, problems in self.stage_problems.items() if problems},
            "decided_at": self.decided_at,
        }


def pin(provider: Any, selection: ProviderSelection) -> Any:
    setattr(provider, "_provider_selection", selection)
    # Kept for the readers that predate this record (active_provider_contract).
    setattr(
        provider,
        "_selection_reason",
        PRIMARY_AVAILABLE if not selection.substituted else "primary_unavailable_or_schema_ineligible",
    )
    return provider


def selection_of(provider: Any) -> ProviderSelection:
    """The decision pinned on the leaf under any number of wrappers; a leaf
    built without one (the admin-row chain, a fixture) serves the vendor it
    names as the configured one."""
    leaf = provider
    for _ in range(8):
        inner = getattr(leaf, "_inner", None)
        if inner is None:
            break
        leaf = inner
    pinned = getattr(leaf, "_provider_selection", None)
    if isinstance(pinned, ProviderSelection):
        return pinned
    name = str(getattr(leaf, "_configured_provider_name", "") or getattr(leaf, "name", "") or "unknown")
    return ProviderSelection(configured=name, effective=name, reason=PRIMARY_AVAILABLE)


def substitution_reason(selection: ProviderSelection) -> str | None:
    """The ledger's `fallback_reason` for a request served by a vendor other
    than the configured one (80 characters, the column's width)."""
    if not selection.substituted:
        return None
    return f"vendor:{selection.configured}>{selection.effective}:{selection.reason}"[:80]


def record_selection(db: Any, *, job_id: str, attempt: int | None, selection: ProviderSelection) -> None:
    """One durable event per attempt, written before the attempt's first request."""
    from app.models.plan_generation_event import PlanGenerationEvent

    db.add(
        PlanGenerationEvent(
            job_id=job_id,
            from_state="running",
            to_state="running",
            event_type=EVENT_TYPE,
            attempt=attempt,
            meta=selection.as_dict(),
        )
    )


def latest_selection(events: Iterable[Any]) -> dict[str, Any] | None:
    """The last recorded decision of the job, as the job read serves it."""
    found: dict[str, Any] | None = None
    for event in events:
        if getattr(event, "event_type", None) == EVENT_TYPE and isinstance(getattr(event, "meta", None), Mapping):
            found = dict(event.meta)
    return found


def check_selection(selection: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The self-check rule: a served vendor other than the configured one must
    carry a stated reason; a stated substitution must name both vendors."""
    if not isinstance(selection, Mapping):
        return []
    configured = str(selection.get("configured") or "")
    effective = str(selection.get("effective") or "")
    reason = str(selection.get("reason") or "")
    violations: list[dict[str, Any]] = []
    if not configured or not effective:
        violations.append({"invariant": "vendor_decision_unnamed", "fields": ["provider_selection"],
                           "detail": {"configured": configured or None, "effective": effective or None}})
        return violations
    if effective != configured and reason in ("", PRIMARY_AVAILABLE):
        violations.append({"invariant": "vendor_substituted_without_reason", "fields": ["provider_selection"],
                           "detail": {"configured": configured, "effective": effective, "reason": reason or None}})
    if effective == configured and reason not in ("", PRIMARY_AVAILABLE):
        violations.append({"invariant": "vendor_reason_without_substitution", "fields": ["provider_selection"],
                           "detail": {"configured": configured, "effective": effective, "reason": reason}})
    return violations
