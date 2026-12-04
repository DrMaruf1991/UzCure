"""Cheap observation of retained call reservations, not a clinical certificate."""

from datetime import datetime, timezone
from typing import Any

from .dispatch_budget import MAX_PHYSICAL_CALLS_PER_JOB, PRESENTATION_STAGE_CAPS, PRESENTATION_STAGES
from .generation_condition import RETIRED_GAP_CONTINUATION_STAGE, STAGE_OWNER


def poll_condition(
    *, reserved_calls: int | None, ledger: list[Any], stage_usage: dict[str, Any] | None = None,
    dispatch_recovery: dict[str, Any] | None = None, status: str | None = None, error_code: str | None = None
) -> dict[str, Any]:
    """Reuse the authorized job read and its separately read call ledger.

    READ COMMITTED can observe a reservation inserted between the two SELECTs.
    A mismatch is explicitly unknown; it is not proof of corruption or a reason
    to change a clinical decision. A 304 retains the earlier observation and
    does not manufacture a fresh certificate. Pending records are reservations,
    not proof that a provider is still executing or that billing is known.
    """
    available = getattr(ledger, "read_available", False)
    count_known = (
        isinstance(reserved_calls, int)
        and not isinstance(reserved_calls, bool)
        and reserved_calls >= 0
    )
    reasons = []
    if not available:
        reasons.append("ledger_unavailable")
    if not count_known:
        reasons.append("reservation_count_unavailable")
    if available and count_known and len(ledger) != reserved_calls:
        reasons.append("snapshot_changed")
    observed = not reasons
    summaries = [value for value in (stage_usage or {}).values() if isinstance(value, dict)]
    historical_calls = 0
    history_incomplete = any(value.get("ledger_coverage_incomplete") for value in summaries)
    for value in summaries:
        prior_count = value.get("physical_calls", value.get("calls"))
        if prior_count is None:
            continue
        if type(prior_count) is not int or prior_count < 0:
            history_incomplete = True
        else:
            historical_calls += prior_count
    history_incomplete = history_incomplete or (count_known and historical_calls > reserved_calls)
    if history_incomplete:
        reasons.append("history_incomplete")
    recognized = observed and all(row[1] in STAGE_OWNER for row in ledger)
    if observed and not recognized:
        reasons.append("unrecognized_stage")
    from .dispatch_recovery_condition import project_dispatch_recovery
    recorded_state = (dispatch_recovery or {}).get("state")
    recovery = project_dispatch_recovery(
        summary=dispatch_recovery or {"checkpoint_state": "not_recorded", "checkpoint_pending_calls": None},
        status=status, error_code=error_code,
        reconciled=recorded_state == "confirmed",
        historically_settled=recorded_state == "settled_historical",
        abandoned=recorded_state == "abandoned",
        not_dispatched=recorded_state == "not_dispatched",
        in_flight_until=(dispatch_recovery or {}).get("in_flight_until"),
        pending_receipts=sum(row[5] == "pending" for row in ledger) if observed else None,
    )
    # Purpose-restricted presentation reservations add only their own slots.
    # They cannot increase the clinical quota or fund duplicate translations.
    presentation_counts = {
        stage: sum(row[1] == stage for row in ledger) if observed else 0
        for stage in PRESENTATION_STAGES
    }
    # A reservation adds its slot only up to its stage cap; an excess never enlarges its own allowance.
    presentation_slots = sum(min(count, PRESENTATION_STAGE_CAPS[stage]) for stage, count in presentation_counts.items())
    presentation_quota_exceeded = any(count > PRESENTATION_STAGE_CAPS[stage] for stage, count in presentation_counts.items())
    limit = MAX_PHYSICAL_CALLS_PER_JOB + presentation_slots + (
        1 if observed and any(row[1] == RETIRED_GAP_CONTINUATION_STAGE for row in ledger) else 0
    )
    if recovery["state"] == "unresolved":
        reasons.append("dispatch_unresolved")
    elif recovery["state"] == "unknown":
        reasons.append("checkpoint_unknown")
    return {
        "version": 1,
        "dispatch_recovery": recovery,
        "scope": "retained_call_ledger",
        "history_coverage": "incomplete" if history_incomplete else "retained_only",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "snapshot_state": "observed" if observed else "unknown",
        "reserved_calls": reserved_calls if count_known else None,
        "physical_call_limit": limit,
        "remaining_calls": max(0, limit - reserved_calls)
        if observed and not history_incomplete
        else None,
        "physical_budget": (
            "within" if reserved_calls <= limit and not presentation_quota_exceeded else "exceeded"
        )
        if observed and not history_incomplete
        else "unknown",
        "stage_ownership": ("recognized" if recognized else "unrecognized")
        if observed
        else "unknown",
        "logical_stage_count": len({STAGE_OWNER[row[1]] for row in ledger}) if recognized else None,
        "recorded_pending_calls": sum(row[5] == "pending" for row in ledger) if observed else None,
        "reasons": reasons,
    }
