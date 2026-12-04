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

# OWNER EXPERIMENT (2026-10-16, application/generation_strategy.py): a single_llm
# job performs the same clinical work in a different order with ONE generative
# request in place of ASSESS and AUTHOR, and fetches no literature. Its
# boundaries are its own; the three stages it does not perform are recorded
# `skipped` (never started) with the stage that replaced them, so the screen
# states "not performed", never "pending", for a job that finished.
SINGLE_REQUEST_STAGE = "author_complete_plan_single_request"
SINGLE_LLM_BOUNDARY_ORDER = (
    "prepare_case",
    "match_exercises",
    SINGLE_REQUEST_STAGE,
    "check_readiness",
    "validate_prescriptions",
    "verify_complete_artifact",
) + OPTIONAL_STAGE_ORDER + CLINICAL_STAGE_ORDER[8:]
SINGLE_LLM_NOT_PERFORMED = ("assess_patient_context", "retrieve_evidence", "author_grounded_rehabilitation_plan")
# Every stage any strategy can record, in display order (the single request sits
# where it runs: after the registry offer).
DISPLAY_ORDER = CLINICAL_STAGE_ORDER[:4] + (SINGLE_REQUEST_STAGE,) + CLINICAL_STAGE_ORDER[4:8] + OPTIONAL_STAGE_ORDER + CLINICAL_STAGE_ORDER[8:]


def _strategy_of(db: Any, job_id: str) -> str | None:
    from app.models.plan_generation_job import PlanGenerationJob
    return db.query(PlanGenerationJob.generation_strategy).filter(PlanGenerationJob.id == job_id).scalar()


def boundary_order(db: Any, job_id: str) -> tuple[str, ...]:
    """The boundary order of THIS job's strategy (generation_strategy.py)."""
    return SINGLE_LLM_BOUNDARY_ORDER if _strategy_of(db, job_id) == "single_llm" else BOUNDARY_ORDER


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


def _append(db: Any, job_id: str, stage: str, state: str, *, replaced_by: str | None = None) -> None:
    db.add(
        PlanGenerationEvent(
            job_id=job_id,
            from_state="running",
            to_state="running",
            event_type=EVENT_TYPE,
            meta={"stage": stage, "state": state, **({"replaced_by": replaced_by} if replaced_by else {})},
        )
    )


def advance_clinical_stage(db: Any, job_id: str, stage: str, *, preceding_stopped: bool = False) -> None:
    """Called inside the fenced progress UPDATE transaction, never from a timer.

    Reaching the next boundary proves the preceding work returned successfully -
    EXCEPT when the run stopped there (`preceding_stopped`: a technical-stop
    draft entering review). Then the active stage is STOPPED, never DONE: the
    stopped draft used to certify the stage it stopped in (staging 05d9d0e9,
    events 9107-9109: Assess active -> Assess done -> prepare_review active).
    A replay of earlier completed work must not move the durable display backward.
    Optional repair boundaries stay inside the third logical verification call.
    """
    order = boundary_order(db, job_id)
    if stage not in order:
        return
    history = _projection_events(db, job_id)
    claim_id = max((event.id for event in history if event.event_type == "claimed"), default=0)
    events = [event for event in history if event.event_type == EVENT_TYPE and event.id > claim_id]
    last = (events[-1].meta or {}) if events else {}
    prior = last.get("stage")
    if prior in order:
        old, new = order.index(prior), order.index(stage)
        if new < old or (new == old and last.get("state") in {"active", "done"}):
            return
        if new > old and last.get("state") == "active":
            _append(db, job_id, prior, "stopped" if preceding_stopped else "done")
    _append(db, job_id, stage, "active")


def finish_clinical_stage(db: Any, job_id: str, terminal: str) -> None:
    """Persist the actual terminal outcome with the job's own terminal write.

    EVERY OPEN STAGE IS SETTLED, not only the last event's. A run reclaimed
    several times replays its boundaries, so earlier stages can be left
    `active` behind the last one; staging 47e0 (4a69ef3) ended failed by the
    deadline sweep after 7 claims with check_readiness, retrieve_evidence and
    verify_complete_artifact still `active` on a terminal job.
    """
    events = _events(db, job_id)
    if not events:
        return
    latest: dict[str, str] = {}
    for event in events:
        meta = event.meta or {}
        if meta.get("stage"):
            latest[str(meta["stage"])] = str(meta.get("state"))
    last = events[-1].meta or {}
    order = boundary_order(db, job_id)
    if terminal in ("succeeded", "needs_clinician_input"):
        # Unchanged: only the last event's open stage is settled. Success alone
        # does not invent completed stages for an older job, and a hold's
        # clinical gate completed (later work was not run).
        if last.get("state") != "active":
            return
        if terminal == "succeeded" and last.get("stage") != "prepare_review":
            return
        _append(db, job_id, last.get("stage"), "done")
        if order is SINGLE_LLM_BOUNDARY_ORDER:
            # The stages this strategy does not perform, stated as such, with the
            # stage that replaced them: never left "pending" on a finished job.
            for stage in SINGLE_LLM_NOT_PERFORMED:
                if stage not in latest:
                    _append(db, job_id, stage, "skipped", replaced_by=SINGLE_REQUEST_STAGE)
        return
    # A failed or cancelled run settles EVERY stage it left open.
    state = "failed" if terminal == "failed" else "skipped"
    for stage in order:
        if latest.get(stage) == "active":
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
    stage_order = tuple(stage for stage in DISPLAY_ORDER if stage in CLINICAL_STAGE_ORDER or stage in recorded)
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
        if row is None or state not in {"active", "done", "failed", "skipped", "stopped"}:
            continue
        row["state"] = state
        if meta.get("replaced_by"):
            row["replaced_by"] = str(meta["replaced_by"])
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
