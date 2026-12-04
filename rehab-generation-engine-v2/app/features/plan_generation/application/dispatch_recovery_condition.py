"""Privacy-safe recovery observation. This never settles or dispatches a call."""

_UNRESOLVED_CODES = frozenset(
    {"CANDIDATE_DISPATCH_UNRESOLVED", "CANDIDATE_TECHNICAL_FAILURE:DISPATCH_UNRESOLVED"}
)
_ACTIVE = frozenset({"queued", "running"})
# Statuses whose run has written its result: no call of theirs is replayed.
_SETTLED = frozenset({"succeeded", "approving", "approved", "rejected"})


def checkpoint_observation(document):
    if document is None:
        return {"checkpoint_state": "not_recorded", "checkpoint_pending_calls": None}
    entries = document.get("entries") if isinstance(document, dict) else None
    if not isinstance(entries, dict):
        return {"checkpoint_state": "unknown", "checkpoint_pending_calls": None}
    calls = [
        value for key, value in entries.items() if isinstance(key, str) and key.startswith("llm:")
    ]
    if any(
        not isinstance(value, dict)
        or value.get("state")
        not in {
            "pending",
            "interrupted",
            "complete",
            "failed",
            "deferred",
            "deferred_at_budget_boundary",
        }
        for value in calls
    ):
        return {"checkpoint_state": "unknown", "checkpoint_pending_calls": None}
    return {
        "checkpoint_state": "observed",
        "checkpoint_pending_calls": sum(
            value.get("state") in {"pending", "interrupted"} for value in calls
        ),
    }


def dispatch_recovery_condition(
    *, checkpoint, status, error_code, reconciled=False, pending_receipts=None, historically_settled=False,
    abandoned=False, not_dispatched=False, in_flight_until=None,
):
    """Raw checkpoint counts remain distinct from confirmed late receipt proof."""
    summary = checkpoint_observation(checkpoint)
    return project_dispatch_recovery(
        summary=summary,
        status=status,
        error_code=error_code,
        reconciled=reconciled,
        pending_receipts=pending_receipts,
        historically_settled=historically_settled,
        abandoned=abandoned,
        not_dispatched=not_dispatched,
        in_flight_until=in_flight_until,
    )


def project_dispatch_recovery(
    *, summary, status, error_code, reconciled=False, pending_receipts=None, historically_settled=False,
    abandoned=False, not_dispatched=False, in_flight_until=None,
):
    """`abandoned`: every reserved call without an answer is past the moment it
    could be in flight; the job stays refused and the patient's next intent is
    admitted (unresolved_dispatch). `not_dispatched`: every uncertain entry was
    proven never sent. `in_flight_until`: when the latest such call can no
    longer be in flight (ISO 8601), or None."""
    pending = bool(summary.get("checkpoint_pending_calls")) or bool(pending_receipts)
    explicit = (error_code or "").strip().upper() in _UNRESOLVED_CODES
    terminal = status in {"failed", "cancelled"}
    if pending and status in _ACTIVE:
        state = "in_flight"
    elif status in _SETTLED and not pending_receipts and summary.get("checkpoint_pending_calls"):
        # A SETTLED job never replays a call: its result (a saved draft or
        # plan) is written and its lease released. A checkpoint entry the run
        # left `pending` while the ledger holds no pending receipt is a call
        # whose answer will never be used - abandoned, not an operator task.
        # Staging 706f/61b8 (84d10aad): an author call aborted at its budget,
        # ledger row closed, checkpoint entry left pending, the finished draft
        # read `unresolved / operator_reconciliation`. Billing uncertainty of
        # such a call is stated by unknown_usage_calls, not here.
        state = "abandoned"
    elif reconciled and not pending_receipts and status == "failed":
        # Current-policy replay proof remains separate from historical settlement.
        state = "confirmed"
    elif historically_settled and not pending_receipts and terminal:
        state = "settled_historical"
    elif abandoned and terminal:
        state = "abandoned"
    elif not_dispatched and not pending_receipts and terminal:
        state = "not_dispatched"
    elif explicit or pending:
        state = "unresolved"
    elif summary.get("checkpoint_state") == "unknown":
        state = "unknown"
    else:
        state = "none_observed"
    return {
        "scope": "retained_checkpoint_and_call_ledger",
        **summary,
        "state": state,
        "in_flight_until": in_flight_until,
        # This observation never grants clinical replay, even for confirmed receipts.
        "replay_authorized": False,
        "owner_action": "operator_reconciliation"
        if state in {"unresolved", "unknown"}
        else "doctor_retry"
        if state == "confirmed"
        else "new_generation"
        if state == "abandoned"
        else "none",
    }
