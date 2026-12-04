"""Clinical work projected only from durable boundaries, including actual repair."""

from __future__ import annotations

from typing import Any
from app.models.plan_generation_event import PlanGenerationEvent

CLINICAL_STAGE_ORDER = (
    "prepare_case",
    "assess_patient_context",
    "check_readiness",
    "match_exercises",
    "retrieve_evidence",
    "author_grounded_rehabilitation_plan",
    "validate_prescriptions",
    "verify_complete_artifact",
    "bind_demonstrations",
    "prepare_review",
)
EVENT_TYPE = "clinical_stage"
CONTRACT_VERSION = "ten-clinical-stages/v1"
OPTIONAL_STAGE_ORDER = (
    "repair_rejected_artifact_paths",
    "recheck_repaired_artifact_paths",
)
BOUNDARY_ORDER = CLINICAL_STAGE_ORDER[:8] + OPTIONAL_STAGE_ORDER + CLINICAL_STAGE_ORDER[8:]


def _events(db: Any, job_id: str) -> list[Any]:
    return (
        db.query(PlanGenerationEvent)
        .filter(
            PlanGenerationEvent.job_id == job_id,
            PlanGenerationEvent.event_type == EVENT_TYPE,
        )
        .order_by(PlanGenerationEvent.id)
        .all()
    )


def _append(db: Any, job_id: str, stage: str, state: str) -> None:
    db.add(
        PlanGenerationEvent(
            job_id=job_id,
            from_state="running",
            to_state="running",
            event_type=EVENT_TYPE,
            meta={"stage": stage, "state": state},
        )
    )


def advance_clinical_stage(db: Any, job_id: str, stage: str) -> None:
    """Called inside the fenced progress UPDATE transaction, never from a timer.

    Reaching the next boundary proves the preceding work returned successfully.
    A replay of earlier completed work must not move the durable display backward.
    Optional repair boundaries stay inside the third logical verification call.
    """
    if stage not in BOUNDARY_ORDER:
        return
    history = _projection_events(db, job_id)
    claim_id = max((event.id for event in history if event.event_type == "claimed"), default=0)
    events = [event for event in history if event.event_type == EVENT_TYPE and event.id > claim_id]
    last = (events[-1].meta or {}) if events else {}
    prior = last.get("stage")
    if prior in BOUNDARY_ORDER:
        old, new = BOUNDARY_ORDER.index(prior), BOUNDARY_ORDER.index(stage)
        if new < old or (new == old and last.get("state") in {"active", "done"}):
            return
        if new > old and last.get("state") == "active":
            _append(db, job_id, prior, "done")
    _append(db, job_id, stage, "active")


def finish_clinical_stage(db: Any, job_id: str, terminal: str) -> None:
    """Persist the actual terminal outcome with the job's own terminal write."""
    events = _events(db, job_id)
    if not events:
        return
    last = events[-1].meta or {}
    if last.get("state") != "active":
        return
    stage = last.get("stage")
    if terminal == "succeeded":
        # Success alone does not invent completed stages for an older job.
        if stage != "prepare_review":
            return
        state = "done"
    elif terminal == "needs_clinician_input":
        # The clinical gate completed with a hold. Later work was not run.
        state = "done"
    else:
        state = "failed" if terminal == "failed" else "skipped"
    _append(db, job_id, stage, state)


def _projection_events(db: Any, job_id: str) -> list[Any]:
    # Lifecycle boundaries detect interrupted intervals; the writer's clinical-
    # only query must retain its existing ordering semantics.
    return (
        db.query(PlanGenerationEvent)
        .filter(PlanGenerationEvent.job_id == job_id)
        .order_by(PlanGenerationEvent.id)
        .all()
    )


def clinical_stages(db: Any, job_id: str, *, events: list[Any] | None = None) -> list[dict[str, Any]]:
    # The Doctor poll reuses these durable rows for lifecycle timing.
    if events is None:
        events = _projection_events(db, job_id)
    if not any(event.event_type == EVENT_TYPE for event in events):
        declared = (
            db.query(PlanGenerationEvent.meta)
            .filter(
                PlanGenerationEvent.job_id == job_id,
                PlanGenerationEvent.event_type == "enqueued",
            )
            .first()
        )
        if not declared or (declared[0] or {}).get("clinical_stage_contract") != CONTRACT_VERSION:
            return []
    recorded = {(event.meta or {}).get("stage") for event in events if event.event_type == EVENT_TYPE}
    # Ten standard stages remain. Optional work appears only after its durable
    # boundary exists; provider call history is not proof of a clinical interval.
    stage_order = tuple(stage for stage in BOUNDARY_ORDER if stage in CLINICAL_STAGE_ORDER or stage in recorded)
    rows = {
        stage: {
            "id": stage,
            "state": "pending",
            "started_at": None,
            "completed_at": None,
            "active_intervals": [],
            "timing_complete": True,
            "active_seconds": None,
        }
        for stage in stage_order
    }
    awaiting_retry_boundary: set[str] = set()
    for event in events:
        if event.event_type != EVENT_TYPE:
            if event.event_type == "manual_retry":
                reset_stage = {
                    "understanding": "assess_patient_context",
                    "evidence": "retrieve_evidence",
                    "authoring": "author_grounded_rehabilitation_plan",
                    "verification": "verify_complete_artifact",
                }.get((event.meta or {}).get("reset_from"))
                if reset_stage:
                    awaiting_retry_boundary.update(
                        stage_order[stage_order.index(reset_stage) :]
                    )
            if event.event_type == "claimed" or (
                event.from_state == "running" and event.to_state != "running"
            ):
                if event.from_state == "running" and event.to_state != "running":
                    for stage in awaiting_retry_boundary:
                        if rows[stage]["active_intervals"]:
                            rows[stage]["timing_complete"] = False
                for interrupted in rows.values():
                    intervals = interrupted["active_intervals"]
                    if intervals and intervals[-1]["completed_at"] is None:
                        # A lease loss/terminal transition is not proof the work
                        # completed at that time. Keep the missing bound explicit.
                        interrupted["timing_complete"] = False
            continue
        meta = event.meta or {}
        row = rows.get(meta.get("stage"))
        state = meta.get("state")
        if row is None or state not in {"active", "done", "failed", "skipped"}:
            continue
        row["state"] = state
        if state == "active":
            awaiting_retry_boundary.discard(row["id"])
            row["started_at"] = row["started_at"] or event.at
            row["completed_at"] = None
            if row["active_intervals"] and row["active_intervals"][-1]["completed_at"] is None:
                row["timing_complete"] = False
            row["active_intervals"].append(
                {
                    "started_at": event.at,
                    "completed_at": None,
                    "state": "active",
                    "start_event_id": event.id,
                    "end_event_id": None,
                }
            )
        else:
            row["completed_at"] = event.at
            intervals = row["active_intervals"]
            if not intervals or intervals[-1]["completed_at"] is not None:
                row["timing_complete"] = False
            else:
                interval = intervals[-1]
                interval.update(completed_at=event.at, state=state, end_event_id=event.id)
                if event.at < interval["started_at"]:
                    row["timing_complete"] = False
    for row in rows.values():
        if row["id"] in awaiting_retry_boundary and row["active_intervals"]:
            row["timing_complete"] = False
        if row["active_intervals"] and row["timing_complete"]:
            row["active_seconds"] = sum(
                (interval["completed_at"] - interval["started_at"]).total_seconds()
                for interval in row["active_intervals"]
                if interval["completed_at"] is not None
            )
    return list(rows.values())
