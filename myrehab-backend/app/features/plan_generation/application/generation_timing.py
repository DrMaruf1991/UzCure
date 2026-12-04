"""Measured generation lifecycle timing from durable transitions, never latest-claim guesses.

The SLO is observational. It never cuts a clinical stage or changes execution
budgets. Its origin is server durable admission, not the browser's click.
"""

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from .dispatch_budget import GENERATION_DEADLINE_SECONDS

_ACTIVE = {"queued", "running"}
_GENERATION_TERMINAL = {"succeeded", "failed", "cancelled", "needs_clinician_input"}
_REVIEW = {"approving", "approved", "rejected"}


def _datetime(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def generation_timing(
    *,
    created_at,
    completed_at,
    status: str,
    events: Iterable[Mapping[str, Any]],
    manual_retry_event: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    origin = _datetime(created_at)
    completed = _datetime(completed_at)
    observed = (_datetime(now) or datetime.now(UTC)) if status in _ACTIVE else completed
    issues: list[str] = []
    if status not in _ACTIVE | _GENERATION_TERMINAL | _REVIEW:
        issues.append("unknown_current_state")
    if origin is None:
        issues.append("missing_admission_timestamp")
    elif observed is not None and observed < origin:
        issues.append("observation_precedes_admission")
    if status in _ACTIVE and completed is not None:
        issues.append("active_job_has_terminal_timestamp")
    if status not in _ACTIVE and completed is None:
        issues.append("missing_terminal_timestamp")
    rows = list(events)
    if not rows:
        issues.append("missing_event_history")
    cursor = origin
    state = "queued"
    intervals = []
    first_dispatch = attempt_start = None
    episode_origin = origin
    episode_first_dispatch = None
    previous_event_at = origin
    for event_index, event in enumerate(rows):
        target = event.get("to_state")
        kind = event.get("event_type")
        # Clinical-stage boundaries share the event ledger but do not change
        # lifecycle state. Terminal writes close the stage after completed_at
        # is captured, so counting that append as another running transition
        # incorrectly invalidates otherwise complete queue/run intervals.
        if kind == "clinical_stage" and event.get("from_state") == target == "running":
            continue
        # Doctor review occurs after generation; it is not queue or execution.
        if target in _REVIEW or not target:
            continue
        if target not in _ACTIVE | _GENERATION_TERMINAL:
            issues.append("unknown_transition_state")
            continue
        at = _datetime(event.get("at"))
        if at is None:
            issues.append("missing_event_timestamp")
            continue
        if previous_event_at and at < previous_event_at:
            issues.append("event_timestamps_out_of_order")
        previous_event_at = at
        # A terminal row timestamps completion before its event is appended;
        # use that authoritative bound rather than counting append latency.
        if observed is not None and at > observed:
            if completed is not None and target in _GENERATION_TERMINAL:
                at = observed
            else:
                issues.append("transition_after_observation")
                continue
        source = event.get("from_state")
        allowed_sources = set(str(source).split("|")) if source else set()
        initial_enqueue = (
            event_index == 0 and kind == "enqueued" and source == "created" and target == "queued"
        )
        if allowed_sources and state not in allowed_sources and not initial_enqueue:
            issues.append("transition_source_mismatch")
        if kind == "claimed" and (state != "queued" or target != "running"):
            issues.append("claim_without_queue_transition")
        if state == "queued" and target == "running":
            first_dispatch = first_dispatch or at
            episode_first_dispatch = episode_first_dispatch or at
            attempt_start = at
        if kind == manual_retry_event:
            if state in _ACTIVE or target != "queued":
                issues.append("retry_without_terminal_transition")
            episode_origin = at
            episode_first_dispatch = None
            attempt_start = None
        if target == state:
            continue
        if cursor is not None:
            if at < cursor:
                issues.append("transition_precedes_interval")
            else:
                intervals.append((state, cursor, at))
        cursor, state = at, target
    if cursor is not None and observed is not None and observed >= cursor:
        intervals.append((state, cursor, observed))
    if status in _ACTIVE and state != status:
        issues.append("current_state_mismatch")
    expected_terminal = "succeeded" if status in _REVIEW else status
    if (
        state in _GENERATION_TERMINAL
        and expected_terminal in _GENERATION_TERMINAL
        and state != expected_terminal
    ):
        issues.append("terminal_state_mismatch")
    # A terminal row bounds completion, but cannot invent an absent dispatch.
    if status in {"succeeded", "approved", "approving"} and state == "queued":
        issues.append("missing_dispatch_transition")
    if status in {"running", "succeeded", "approved", "approving"} and first_dispatch is None:
        issues.append("missing_dispatch_transition")
    issues = sorted(set(issues))
    valid = not issues

    def elapsed(start):
        return (
            round((observed - start).total_seconds(), 6)
            if start and observed is not None and observed >= start
            else None
        )

    def seconds(target, since=None):
        if not valid:
            return None
        return round(
            sum(
                max(0.0, (end - max(start, since or start)).total_seconds())
                for state, start, end in intervals
                if state == target and (since is None or end >= since)
            ),
            6,
        )

    def iso(value):
        return value.isoformat() if value else None

    total = elapsed(origin)
    episode_elapsed = elapsed(episode_origin) if valid else None
    return {
        "contract_version": "generation-timing/1.0.0",
        "clock_origin": "durable_server_admission",
        "observed_at": iso(observed),
        "admitted_at": iso(origin),
        "first_dispatch_at": iso(first_dispatch) if valid else None,
        "current_attempt_started_at": iso(attempt_start) if valid else None,
        "current_attempt_run_seconds": seconds("running", attempt_start) if attempt_start else None,
        "current_attempt_elapsed_seconds": elapsed(attempt_start) if valid else None,
        "queue_seconds": seconds("queued"),
        "run_seconds": seconds("running"),
        "end_to_end_seconds": total,
        "episode_started_at": iso(episode_origin) if valid else None,
        "episode_first_dispatch_at": iso(episode_first_dispatch) if valid else None,
        "episode_queue_seconds": seconds("queued", episode_origin),
        "episode_run_seconds": seconds("running", episode_origin),
        "episode_elapsed_seconds": episode_elapsed,
        "slo_objective_seconds": GENERATION_DEADLINE_SECONDS,
        "slo_exceeded": total > GENERATION_DEADLINE_SECONDS if total is not None else None,
        "episode_slo_exceeded": episode_elapsed > GENERATION_DEADLINE_SECONDS
        if episode_elapsed is not None
        else None,
        "intervals_known": valid,
        "timing_issues": issues,
    }
