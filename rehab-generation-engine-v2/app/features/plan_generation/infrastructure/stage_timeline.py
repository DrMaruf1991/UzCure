"""SQL-backed stage timing read model for the generation API.

WHY THIS IS READ FROM THE CALL LEDGER AND NOWHERE ELSE

The progression screen has to show a doctor that something is happening during
an authoring call that runs for three minutes. The tempting way to do that is a
timer in the browser: note when the step name changed, count up, draw a bar.
That is the one thing the brief forbids -- an animation timer standing in for
progress. It also lies the moment the tab is reloaded, because the browser's
observation of a transition is not a fact about the run.

The durable facts already exist. ``plan_generation_calls`` gets a row when a
call STARTS (``started_at`` defaults to now()) and the row is closed with
``ended_at``/``latency_ms`` when it returns. So at any instant during a run the
database already knows which stages finished, how long each took, and which one
is in flight since when. Nothing here is derived, inferred or interpolated, and
a reader who reloads the page -- or opens it on another machine -- sees exactly
the same numbers, because they are the same rows.

``job.stage_usage`` cannot serve this: ``record_usage`` runs once, in the
worker's terminal ``finally``, so it is null for the entire life of the run and
only appears after the doctor no longer needs it.

WHAT IS DELIBERATELY ABSENT

Evidence retrieval is not an LLM call and has no ledger row, so it is not
reported here rather than being estimated. It measured 4-5 s against ~320 s of
generation on the four production runs of 2026-09-07, so what is missing is
about 1.4% of the elapsed time -- and inventing a bar for it would be exactly
the fabrication this module exists to avoid.

A stage is reported as running only while a row for it is open. A stage whose
calls all ended without one completing is reported failed, not silently
dropped: a doctor watching a retry needs to see that the first attempt ended.
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from typing import Any

# A stage the client should never draw as clinical work: it is the pipeline's
# own bounded correction pass, and it is disclosed on the plan, not the dial.
_ORDER_HINT = (
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
    "repair_rejected_artifact_paths",
    "recheck_repaired_artifact_paths",
)


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return None


TERMINAL_STATUSES = frozenset(
    {"succeeded", "failed", "needs_clinician_input", "cancelled", "expired"}
)
# The only statuses in which a provider call can still be in flight. Every other
# status is past generation: the review states (approving, approved, rejected)
# were missing from the terminal set above, so an orphan row on an APPROVED plan
# read "running" (astra A05-3). Deciding by what is still generating covers
# every review state, and any added later, without listing them.
_GENERATING_STATUSES = frozenset({"queued", "running"})


def stage_timeline(db: Any, *, job_id: str, job_status: str | None = None) -> list[dict[str, Any]]:
    """Per-stage wall-clock timing for one job, oldest stage first.

    One indexed SELECT on ``job_id``. Returns ``[]`` when the ledger holds
    nothing for the job, which is the correct answer for a queued run and for
    any job whose calls were never recorded -- an empty list renders as no
    timing rather than as zero seconds.

    NO SESSION MEANS NO TIMING, NOT A BROKEN POLL. Timing is the least
    important thing this endpoint returns; status, verdict and the hold reason
    are what a doctor's screen cannot do without. If the ledger cannot be read
    -- no session, or a query that fails -- the screen shows no durations and
    every other field still arrives.
    """
    return stage_timeline_from_rows(stage_timeline_rows(db, job_id=job_id), job_status=job_status)


class LedgerRows(list[Any]):
    """List-compatible read result distinguishing an empty ledger from a failed read."""

    def __init__(self, rows: Any, *, read_available: bool):
        super().__init__(rows)
        self.read_available = read_available


def ledger_projection_columns() -> tuple[Any, ...]:
    """Identical non-encrypted fields for the ETag and the body read."""
    from app.models.plan_generation_call import PlanGenerationCall as Call

    return (
        Call.id,
        Call.stage,
        Call.started_at,
        Call.ended_at,
        Call.latency_ms,
        Call.outcome,
        Call.attempt_no,
        Call.model,
        Call.input_tokens,
        Call.output_tokens,
        Call.cached_tokens,
        Call.reasoning_tokens,
        Call.estimated_cost_usd,
    )


def ledger_fingerprint(rows: list[Any]) -> str:
    """Private hash only; operator fields and encrypted artifacts never leave it."""
    if not getattr(rows, "read_available", False):
        return "unavailable"
    payload = json.dumps([list(row) for row in rows], default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def stage_timeline_rows(db: Any, *, job_id: str) -> list[Any]:
    """The job's ledger rows, oldest first: ``(id, stage, started_at, ended_at,
    latency_ms, outcome, ...usage)`` from one indexed SELECT on ``job_id``, or ``[]``
    when there is no session or the read fails (see stage_timeline)."""
    if db is None:
        return LedgerRows([], read_available=False)

    from app.models.plan_generation_call import PlanGenerationCall

    try:
        rows = (
            db.query(*ledger_projection_columns())
            .filter(PlanGenerationCall.job_id == job_id)
            .order_by(PlanGenerationCall.id.asc())
            .all()
        )
        return LedgerRows(rows, read_available=True)
    except Exception:  # pragma: no cover - defensive, see stage_timeline
        return LedgerRows([], read_available=False)


def _workflow_seconds(rows: list[Any], start: Any, end: Any) -> dict[str, float | None]:
    """Union of measured call intervals inside the accepted workflow window.

    Physical accounting remains untouched. Overlapping calls count once as
    clinical elapsed time; absent timestamps are unknown, never guessed.
    """

    def timestamp(value: Any) -> float | None:
        try:
            parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
            if not isinstance(parsed, datetime) or parsed.tzinfo is None:
                return None
            return parsed.timestamp()
        except (ValueError, TypeError, OverflowError):
            return None

    lower, upper = timestamp(start), timestamp(end)
    intervals: dict[str, list[tuple[float, float]]] = {}
    unknown: set[str] = set()
    for _, stage, started, ended, _, _ in rows:
        name = str(stage or "unattributed")
        spans = intervals.setdefault(name, [])
        a, b = timestamp(started), timestamp(ended) if ended is not None else upper
        if lower is None or upper is None or upper < lower or a is None or b is None or b < a:
            # A row that starts after accepted cancellation contributes no work
            # to this workflow, even if its cleanup remains open.
            if (
                lower is not None
                and upper is not None
                and a is not None
                and upper >= lower
                and a >= upper
            ):
                continue
            unknown.add(name)
            continue
        a, b = max(a, lower), min(b, upper)
        if b > a:
            spans.append((a, b))
    result: dict[str, float | None] = {}
    for name, spans in intervals.items():
        if name in unknown:
            result[name] = None
            continue
        merged: list[list[float]] = []
        for a, b in sorted(spans):
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        result[name] = round(sum(b - a for a, b in merged), 2)
    return result


def stage_timeline_from_rows(
    rows: list[Any],
    *,
    job_status: str | None = None,
    after_call_id: int | None = None,
    workflow_started_at: datetime | str | None = None,
    workflow_ended_at: datetime | str | None = None,
) -> list[dict[str, Any]]:
    """stage_timeline over rows already read. ``after_call_id`` keeps only the
    calls above it: a manual retry's call floor, so one C2 episode."""
    # Usage and timing share the same indexed read. Timing needs only these
    # six columns; callers with legacy six-column fixtures remain supported.
    rows = [row[:6] for row in rows]
    by_stage: dict[str, dict[str, Any]] = {}
    for call_id, stage, started_at, ended_at, latency_ms, outcome in rows:
        if after_call_id is not None and call_id <= after_call_id:
            continue
        name = str(stage or "unattributed")
        entry = by_stage.setdefault(
            name,
            {
                "stage": name,
                "started_at": started_at,
                "ended_at": ended_at,
                "seconds": 0.0,
                "calls": 0,
                "open": 0,
                "completed": 0,
            },
        )
        entry["calls"] += 1
        if started_at is not None and (
            entry["started_at"] is None or started_at < entry["started_at"]
        ):
            entry["started_at"] = started_at
        if ended_at is None:
            entry["open"] += 1
        else:
            if entry["ended_at"] is None or ended_at > entry["ended_at"]:
                entry["ended_at"] = ended_at
            # Measured latency when the provider reported it; otherwise the
            # row's own span. Never a guess: a row with neither contributes
            # nothing and the stage simply reads shorter than it ran.
            if latency_ms is not None:
                entry["seconds"] += float(latency_ms) / 1000.0
            elif started_at is not None:
                entry["seconds"] += max(0.0, (ended_at - started_at).total_seconds())
        if str(outcome or "") == "completed":
            entry["completed"] += 1

    # AN OPEN ROW ON A FINISHED JOB IS NOT A RUNNING CALL.
    #
    # Production job 9ad3c0a6 (Uzbek, 2026-09-08) SUCCEEDED and delivered a
    # plan, and `assess_patient_context` had two ledger rows of which one was
    # never closed -- no ended_at, no outcome. Reported naively that stage read
    # "running" forever, so a doctor looking at a delivered plan would be told
    # the case was still being read. A row that outlived its job did not finish;
    # it was abandoned, and the only honest thing to do is to stop counting it
    # as work in progress and report what the CLOSED rows actually measured.
    status = (job_status or "").strip()
    finished = bool(status) and status not in _GENERATING_STATUSES

    out: list[dict[str, Any]] = []
    for entry in by_stage.values():
        if entry["open"] and not finished:
            state = "running"
        elif entry["completed"]:
            state = "complete"
        elif entry["open"]:
            # Finished job, no call in this stage ever reported an outcome.
            state = "unknown"
        else:
            state = "failed"
        timed = state not in {"running", "unknown"}
        stage_rows = [
            row for row in rows
            if str(row[1] or "unattributed") == entry["stage"]
            and (after_call_id is None or row[0] > after_call_id)
        ]
        # Provider effort is additive; elapsed occupied time is not. Preserve
        # the former contract in seconds and expose the measured interval union
        # separately so parallel verification never doubles the visible clock.
        wall_seconds = None
        if timed and stage_rows and all(
            isinstance(row[2], datetime) and isinstance(row[3], datetime)
            for row in stage_rows
        ):
            wall_seconds = _workflow_seconds(
                stage_rows,
                min(row[2] for row in stage_rows),
                max(row[3] for row in stage_rows),
            ).get(entry["stage"])
        out.append(
            {
                "stage": entry["stage"],
                "state": state,
                "started_at": _iso(entry["started_at"]),
                "ended_at": _iso(entry["ended_at"]) if timed else None,
                "seconds": round(entry["seconds"], 2) if timed else None,
                "wall_seconds": wall_seconds,
                "calls": entry["calls"],
            }
        )

    def key(row: dict[str, Any]) -> tuple[Any, ...]:
        hint = _ORDER_HINT.index(row["stage"]) if row["stage"] in _ORDER_HINT else len(_ORDER_HINT)
        return (row["started_at"] or "", hint)

    out.sort(key=key)
    if job_status == "cancelled":
        workflow = _workflow_seconds(
            [row for row in rows if after_call_id is None or row[0] > after_call_id],
            workflow_started_at,
            workflow_ended_at,
        )
        for row in out:
            row["workflow_seconds"] = workflow.get(row["stage"])
    return out
