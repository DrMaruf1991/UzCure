"""`review` on GET /plans/jobs/{id}: the plan-review contract, computed on read.

Assembled from the stored result and the job's state (contract version
CONTRACT_VERSION; published schema contract/plan-review.schema.json):

    readiness       approval_readiness.readiness - the blockers the approve
                    route raises from, for the revision shown
    decision_queue  what the doctor must decide (review_queue.split_review):
                    a safety decision, or an item approval is refused on
    notes           every other review record, read-only: editable content
                    confirmed by approving, and audit records (UI-R9)
    counts          review_queue.queue_counts - from those two lists alone
    exercises       review_exercises.exercise_semantics - media state and dose
                    field semantics per exercise
    plan_fields     the plan-level scheduling fields (PLAN_FIELD_SEMANTICS):
                    unit and value state

A projection, never stored, never taken back from a client (an edit's body
has no `review` key: it is not plan content).
"""

from __future__ import annotations

from typing import Any

# 1.1.0 (2026-10-11, minimum safety layer): every decision-queue item states
# its `gate` and `counts.by_gate`; the self_check kind left the queue (engine
# telemetry); each exercise dose field is {value, state, unit} with state in
# stated | missing | not_applicable | not_stated_ok (UI-R2).
# 1.2.0 (2026-10-11), one version for two roots shipped together:
# * UI-R9: `decision_queue` holds decisions only; editable notes and records
#   moved to `notes`; no media question exists (media state is
#   `exercises[].media`); counts count decisions, plus `notes`/`notes_by_gate`.
# * 4.1: every plan row has a server identity (domain/plan_rows).
#   `decision_queue[].targets` and `notes[].targets` name each row's CURRENT
#   path in every list (1.1.0: exercises only; other rows kept the authored
#   position and the client shifted it), and `result.findings[i].row` =
#   {occurrence_id, path, delivered} places every row finding. A client must
#   not shift a target or a finding path by the withheld units any more.
CONTRACT_VERSION = "plan-review/1.2.0"

# PLAN_FIELD_SEMANTICS (pipeline/claim_paths.py) states what each value means:
# a null start date is an undated plan that starts on its approval date (PL-8),
# a post-discharge cap of 0 is "no separate cap", an empty reward day is valid.
# Encoded as states, with the unit each value is written in.
_PLAN_FIELD_UNITS = {
    "plan_metadata.start_date": "iso_date",
    "plan_metadata.post_discharge_cap_weeks": "week",
    "plan_metadata.reward_day": "weekday",
}


def _plan_field_state(path: str, value: Any) -> str:
    if path == "plan_metadata.start_date":
        return "stated" if isinstance(value, str) and value.strip() else "default_on_approval"
    if path == "plan_metadata.post_discharge_cap_weeks":
        if value is None:
            return "missing"
        return "not_applicable" if value == 0 else "stated"
    return "stated" if isinstance(value, str) and value.strip() else "not_applicable"


def plan_fields(view: Any) -> list[dict[str, Any]]:
    from app.features.plan_generation.application.pipeline.claim_paths import PLAN_FIELD_SEMANTICS

    metadata = view.get("plan_metadata") if isinstance(view, dict) else None
    metadata = metadata if isinstance(metadata, dict) else {}
    return [
        {
            "path": path,
            "unit": _PLAN_FIELD_UNITS[path],
            "state": _plan_field_state(path, metadata.get(path.split(".", 1)[1])),
        }
        for path in PLAN_FIELD_SEMANTICS
    ]


def build_review(
    *,
    status: str | None,
    episode_status: str | None,
    edit_count: int | None,
    result: Any,
    view: Any,
) -> dict[str, Any]:
    """The `review` object of a job read.

    `result` is the stored result approval reads (job.result); `view` is the
    doctor's projection of it (routes._clinical_result_view), from which media
    and dose semantics are read so they match the document on screen.
    """
    from app.features.plan_generation.application.approval_readiness import (
        Blocker,
        readiness,
    )
    from app.features.plan_generation.application.review_exercises import exercise_semantics
    from app.features.plan_generation.application.review_queue import queue_counts, review_records, split_review

    revision = int(edit_count or 0)
    ready = readiness(status=status, result=result, episode_status=episode_status, edit_count=revision)
    blockers = [Blocker(b["reason"], b["details"]) for b in ready["blockers"]]
    decisions, notes = split_review(review_records(result, blockers=blockers, revision=revision))
    return {
        "contract_version": CONTRACT_VERSION,
        "revision": revision,
        "readiness": ready,
        "decision_queue": decisions,
        "notes": notes,
        "counts": queue_counts(decisions, notes),
        "exercises": exercise_semantics(view, approved=status == "approved"),
        "plan_fields": plan_fields(view) if isinstance(view, dict) else [],
    }
