"""Measured generation lifecycle timing from durable transitions, never latest-claim guesses.

The SLO is observational. It never cuts a clinical stage or changes execution
budgets. Its origin is server durable admission, not the browser's click.
"""

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from .dispatch_budget import generation_deadline_seconds
from .generation_outcome import COMPLETED_FOUR_LANGUAGE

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
    machine_generation_complete: bool | None = None,
    outcome: str | None = None,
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

    def seconds(target, since=None, until=None):
        if not valid:
            return None
        return round(
            sum(
                max(0.0, (min(end, until or end) - max(start, since or start)).total_seconds())
                for state, start, end in intervals
                if state == target and (since is None or end >= since)
                and (until is None or start <= until)
            ),
            6,
        )

    # A HOLD AFTER DISPATCH IS GENERATION TIME, NOT QUEUE TIME (staging job
    # bbc6df55, 2026-10-10). A wait for the AI service or a source permission
    # returns the row to `queued`; summing every queued interval as "queue"
    # reported ~105 s of a permission hold as time before the work began, and
    # the remaining run looked comfortably inside the objective on a job the
    # deadline ended. Queue is only the time before the first dispatch; every
    # queued interval after it is a wait inside the generation.
    def queued_split(origin_at, dispatch_at):
        if not valid:
            return None, None
        if dispatch_at is None:
            return seconds("queued", origin_at), 0.0
        before = seconds("queued", origin_at, dispatch_at)
        after = seconds("queued", dispatch_at)
        return before, after

    def iso(value):
        return value.isoformat() if value else None

    total = elapsed(origin)
    queue_before, wait_after = queued_split(origin, first_dispatch)
    episode_queue_before, episode_wait_after = queued_split(episode_origin, episode_first_dispatch)
    generation_elapsed = elapsed(first_dispatch) if valid else None
    episode_elapsed = elapsed(episode_origin) if valid else None
    # The objective is the owner's 240 s target, NOT the execution ceiling
    # (dispatch_budget.GENERATION_SLO_SECONDS); measured end to end, queue and
    # any wait for the AI service included, so it is observational. A configured
    # ceiling below the target lowers the objective with it.
    from .dispatch_budget import GENERATION_SLO_SECONDS

    objective = min(GENERATION_SLO_SECONDS, generation_deadline_seconds())
    four_language_time_known = (
        machine_generation_complete is True
        and valid
        and status in {"succeeded"} | _REVIEW
        and completed is not None
        and total is not None
    )
    return {
        "contract_version": "generation-timing/1.0.0",
        "clock_origin": "durable_server_admission",
        "observed_at": iso(observed),
        "admitted_at": iso(origin),
        "first_dispatch_at": iso(first_dispatch) if valid else None,
        "current_attempt_started_at": iso(attempt_start) if valid else None,
        "current_attempt_run_seconds": seconds("running", attempt_start) if attempt_start else None,
        "current_attempt_elapsed_seconds": elapsed(attempt_start) if valid else None,
        "queue_seconds": queue_before,
        "wait_seconds": wait_after,
        "run_seconds": seconds("running"),
        # First dispatch to the end: running and every hold after it.
        "generation_seconds": generation_elapsed,
        "end_to_end_seconds": total,
        "episode_started_at": iso(episode_origin) if valid else None,
        "episode_first_dispatch_at": iso(episode_first_dispatch) if valid else None,
        "episode_queue_seconds": episode_queue_before,
        "episode_wait_seconds": episode_wait_after,
        "episode_run_seconds": seconds("running", episode_origin),
        "episode_elapsed_seconds": episode_elapsed,
        "slo_objective_seconds": objective,
        # Lifecycle end is also recorded for incomplete drafts. It is never
        # evidence of the complete four-language generation SLO by itself.
        "machine_generation_complete": machine_generation_complete,
        "four_language_completion_seconds": total if four_language_time_known else None,
        # Met only by the complete four-language outcome (the same rule as objective_met;
        # staging 2026-10-17 15:11, job 853398da: True on a draft_incomplete record while the
        # watchdog's W-11 read the outcome - two definitions on one build).
        "four_language_slo_met": (
            total <= objective
            if four_language_time_known and (
                outcome == COMPLETED_FOUR_LANGUAGE
                # a record that states no outcome (earlier builds) is read by its completion flag
                or (outcome is None and machine_generation_complete is True)
            )
            else False if (machine_generation_complete is False or (outcome is not None and outcome != COMPLETED_FOUR_LANGUAGE))
            else None
        ),
        "slo_exceeded": total > objective if total is not None else None,
        # THE OBJECTIVE IS MET ONLY BY A COMPLETE FOUR-LANGUAGE PLAN within it
        # (spec §12). A technical stop or an incomplete draft never meets it,
        # however early it ended (staging S2: objective_met was true while
        # four_language_slo_met was false); None while the outcome is not known.
        "objective_met": (
            None if outcome is None or total is None
            else outcome == COMPLETED_FOUR_LANGUAGE and total <= objective
        ),
        "outcome": outcome,
        "episode_slo_exceeded": episode_elapsed > objective
        if episode_elapsed is not None
        else None,
        "intervals_known": valid,
        "timing_issues": issues,
    }
