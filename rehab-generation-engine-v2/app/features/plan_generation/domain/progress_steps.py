"""The server's stage vocabulary — the single list of names a job can report.

WHY THIS EXISTS (audit H1 C-3, Graph 9). The generation reported sixteen step
names from sixteen scattered `report(...)` string literals, and the doctor's
dial mapped the ones it happened to know. Two consequences, both measured:

* the six names the map did not know rendered as "queued", so a healthy run
  showed 0/10 for minutes (fixed once in the interface, in August, by adding
  entries — a fix that leaves the next new stage equally invisible);
* verification has NO step of its own, so all three paid failures of
  2026-09-03 persisted `progress_step=claim_grounding` while the stage that
  actually failed was `claim_verification`. Every forensic reading of those
  failures starts from the wrong stage, and a doctor watching the dial was
  told the plan was being authored while it was being checked.

The names live here, in the domain, so that:
  1. the worker and the pipeline emit only names from this list (a typo or a
     new stage that forgets the interface is a test failure, not a silent
     "queued");
  2. the server computes the doctor's three phases from it (`phases_for`), so a
     stage added on the server can never render as nothing;
  3. the durable `progress_step` column has a stated vocabulary.

Ordering is the pipeline's own order and is meaningful: the dial derives
progress from the index.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence


# PROGRAM CONTRACT C3: every value `progress_step` may hold for the three-call
# pipeline, in pipeline order. A writer that persists anything else fails
# tests/unit/test_progress_vocabulary_is_c3.py.
PROGRESS_STEPS: tuple[str, ...] = (
    "queued",
    "waiting_for_capacity",
    # Lifecycle, not a phase: an attempt ended for a transient cause and the job
    # resumes on its own after a backoff (jobs/ai_service_wait, decision D-1).
    "waiting_for_ai_service",
    "prepare_case",
    "assess_patient_context",
    "check_readiness",
    "match_exercises",
    "retrieve_evidence",
    "author_grounded_rehabilitation_plan",
    # single_llm experiment: its one generative request (generation_strategy.py).
    "author_complete_plan_single_request",
    "validate_prescriptions",
    "verify_complete_artifact",
    "repair_rejected_artifact_paths",
    "recheck_repaired_artifact_paths",
    "bind_demonstrations",
    "prepare_review",
    "awaiting_restart",
    "resuming_after_restart",
    "presentations_incomplete",
    "done",
)

ALL_STEPS: tuple[str, ...] = PROGRESS_STEPS


def is_known_step(step: str | None) -> bool:
    return (step or "").strip() in ALL_STEPS


# The three phases the doctor's instrument draws (C3), and which step belongs to
# which. A lifecycle step (queued, waiting, restart, done) belongs to none.
PHASE_UNDERSTANDING = "understanding"
PHASE_CONSTRUCTING = "constructing"
PHASE_VERIFYING = "verifying"
PHASE_ORDER: tuple[str, ...] = (PHASE_UNDERSTANDING, PHASE_CONSTRUCTING, PHASE_VERIFYING)

_STEP_PHASE: dict[str, str] = {
    "prepare_case": PHASE_UNDERSTANDING,
    "check_readiness": PHASE_UNDERSTANDING,
    "match_exercises": PHASE_CONSTRUCTING,
    "validate_prescriptions": PHASE_VERIFYING,
    "bind_demonstrations": PHASE_VERIFYING,
    "prepare_review": PHASE_VERIFYING,
    "assess_patient_context": PHASE_UNDERSTANDING,
    "retrieve_evidence": PHASE_CONSTRUCTING,
    "author_grounded_rehabilitation_plan": PHASE_CONSTRUCTING,
    "verify_complete_artifact": PHASE_VERIFYING,
    "repair_rejected_artifact_paths": PHASE_VERIFYING,
    "recheck_repaired_artifact_paths": PHASE_VERIFYING,
}

_SUCCEEDED = frozenset({"succeeded", "approving", "approved", "rejected"})
# Stopped with nothing failed: the hold and the cancel keep the step.
_HALTED = frozenset({"needs_clinician_input", "cancelled"})


def phase_of_step(step: str | None) -> str | None:
    """The phase a step belongs to, or None for a lifecycle step."""
    step = (step or "").strip()
    return _STEP_PHASE.get(step)


def phases_for(
    step: str | None,
    status: str | None,
    timeline: Sequence[Mapping[str, Any]] = (),
    outcome: str | None = None,
    job_timeline: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """The three phases (C3), from the DURABLE step, status and stage timeline.

    `timeline` is the CURRENT episode's (C2: the calls above the latest manual
    retry's floor), so a retry starts its own dial while a crash resume stays
    on the one it had. Always three rows, in flight too (F9). The run is at the
    further of the phase its step names and the furthest one its episode's
    ledger shows started, so a restart that rewrites the step to a lifecycle
    value, or a resume replaying completed layers, never moves the instrument
    backwards (A-DUR-5), stopped or not. A failed run marks that phase failed
    and skips the rest. A held or cancelled run keeps its finished phases done,
    the one it stopped in too when every call it made there completed, and the
    rest pending. Times come from the ledger rows only; a phase with none has
    none.
    """
    rows = {
        phase: {"id": phase, "state": "pending", "started_at": None, "completed_at": None}
        for phase in PHASE_ORDER
    }
    furthest = -1
    complete: set[str] = set()
    incomplete: set[str] = set()
    for entry in timeline or ():
        phase = phase_of_step(str(entry.get("stage") or ""))
        if phase is None:
            continue
        row = rows[phase]
        started, ended = entry.get("started_at"), entry.get("ended_at")
        if started and (row["started_at"] is None or started < row["started_at"]):
            row["started_at"] = started
        if ended and (row["completed_at"] is None or ended > row["completed_at"]):
            row["completed_at"] = ended
        (complete if entry.get("state") == "complete" else incomplete).add(phase)
        furthest = max(furthest, PHASE_ORDER.index(phase))
    stepped = phase_of_step(step)
    at = max(furthest, PHASE_ORDER.index(stepped) if stepped else -1)
    status = (status or "").strip()
    # The persisted typed outcome (application/generation_outcome.STOPPED_TECHNICAL;
    # the domain layer imports no application code).
    if outcome == "stopped_technical" and status in _SUCCEEDED:
        # A saved technical-stop draft is `succeeded` for its readers, but no
        # phase after the stop ran: the dial reads it as the stop it is, the
        # same rule as the artifact's own progress_phases (outcome.phases():
        # the last reached layer `stopped`, nothing after it). Staging job
        # bbc6df55 drew constructing and verifying done on an empty draft.
        status = "failed"
    # THE LEDGER PROVES A PHASE'S PAID WORK (application/job_truth). A settled
    # run's phase reads `done` only when the WHOLE job's ledger (every episode:
    # a resume or retry may reuse an earlier episode's completed call) shows a
    # completed call in it. Attempted and never completed reads `failed`; never
    # attempted reads `skipped`. Without any ledger row (older/fixture jobs)
    # nothing is proven either way and the status rule stands. This replaces
    # `presentations_incomplete -> verifying pending` (727bdd4): a terminal
    # job's verification that ran is not pending; four-language readiness is
    # stated by generation_completion, not by the dial (staging 4df1, 84d10aad).
    proven: dict[str, str] = {}
    for entry in job_timeline or ():
        phase = phase_of_step(str(entry.get("stage") or ""))
        if phase is None:
            continue
        if entry.get("state") == "complete":
            proven[phase] = "done"
        else:
            proven.setdefault(phase, "failed")
    for index, phase in enumerate(PHASE_ORDER):
        row = rows[phase]
        finished = phase in complete and phase not in incomplete
        if status in _SUCCEEDED and proven:
            row["state"] = proven.get(phase, "skipped")
        elif status in _SUCCEEDED or index < at or (index == at and status in _HALTED and finished):
            row["state"] = "done"
        elif status == "failed":
            row["state"] = "failed" if index == at else "skipped"
        elif index == at and status not in _HALTED:
            row["state"] = "active"
        if row["state"] != "done":
            row["completed_at"] = None
    return [rows[phase] for phase in PHASE_ORDER]
