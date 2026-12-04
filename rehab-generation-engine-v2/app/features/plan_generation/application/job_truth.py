"""ONE OWNER OF WHAT A JOB SAYS ABOUT ITSELF (silent-roots audit, 2026-10-13).

A job read carries several projections of one run: `clinical_stages` (events),
`stage_timeline` (the physical call ledger), `phases` (step + status + ledger),
`generation_completion` and `__meta.presentation` (the four presentations),
`condition` (checkpoint + ledger). Each used to be derived on its own and each
was repaired on its own, so they disagreed silently on staging build 84d10aad:
jobs 706f/61b8 read author `failed` in the ledger and `done` in clinical_stages;
4df1 read verify `complete` in the ledger and `pending` in phases; nothing in
the response said so.

Two rules live here:

1. The physical call ledger is the only authority on whether a model stage's
   work completed. A clinical stage may read `done` only when the ledger shows
   a completed call for it (`reconcile_clinical_stages`). Events record that a
   boundary was reached; reaching a boundary on a replay is not proof that the
   paid work before it returned.
2. Every read states its own consistency (`self_check`): the cross-projection
   invariants are evaluated on the exact body being served, and each violation
   is named with the fields that disagree. A consumer (the live probe, the
   doctor's screen, an auditor) asserts `consistent`, instead of discovering a
   contradiction by luck.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from .generation_outcome import STOPPED_TECHNICAL

CONTRACT_VERSION = "job-self-check/2"
# The clinical stages that are physical model calls, named as the ledger names them.
MODEL_STAGES = frozenset(
    {"assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact",
     # single_llm experiment (generation_strategy.py): its one generative request.
     "author_complete_plan_single_request"}
)
_DONE = frozenset({"done", "complete"})
_TERMINAL_LIVENESS = "terminal"
_SETTLED = frozenset({"succeeded", "approving", "approved", "rejected", "failed"})
_ENDED = frozenset({"failed", "cancelled"})


def ledger_states(timeline: Iterable[Mapping[str, Any]] | None) -> dict[str, str]:
    """{model stage: ledger state} over the WHOLE job's ledger (every episode)."""
    return {
        str(row.get("stage")): str(row.get("state"))
        for row in timeline or ()
        if isinstance(row, Mapping) and row.get("stage") in MODEL_STAGES
    }


def reconcile_clinical_stages(
    rows: list[dict[str, Any]],
    timeline: Iterable[Mapping[str, Any]] | None,
    *,
    outcome: str | None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """clinical_stages as the durable evidence states them, in this order of authority.

    1. A MODEL stage with ledger rows reads what the ledger proves: a completed
       call is `done` (a replay may have re-opened it, or a terminal sweep
       settled it `failed`: Fable FABLE-AUDIT-2 C1/C2); attempted and never
       completed is `stopped` on a technical-stop draft and `failed` otherwise;
       a call still `running` keeps its recorded state.
    2. Any other stage still `active` on a SETTLED job is closed: `done` when a
       later stage reached `done` (the run passed it; a replay left it open, C3),
       else `failed`/`skipped` on a failed/cancelled job and `stopped` on a job
       that settled with a result (interrupted, never certified).
    3. Everything else is left as recorded (no evidence either way; older and
       fixture jobs have no ledger).
    """
    ledger = ledger_states(timeline)
    out = [dict(row) for row in rows]
    for row in out:
        stage = row.get("id")
        observed = ledger.get(str(stage))
        if stage in MODEL_STAGES and observed is not None and observed != "running":
            if observed == "complete":
                row["state"] = "done"
            elif row.get("state") in {"done", "active"}:
                row["state"] = "stopped" if outcome == STOPPED_TECHNICAL else "failed"
    if status in _SETTLED or status == "cancelled":
        for index, row in enumerate(out):
            if row.get("state") != "active":
                continue
            if any(later.get("state") == "done" for later in out[index + 1:]):
                row["state"] = "done"
            elif status == "failed":
                row["state"] = "failed"
            elif status == "cancelled":
                row["state"] = "skipped"
            else:
                row["state"] = "stopped"
    return out


def _violation(invariant: str, fields: list[str], **detail: Any) -> dict[str, Any]:
    return {"invariant": invariant, "fields": fields, "detail": detail}


def self_check(body: Mapping[str, Any]) -> dict[str, Any]:
    """The served body's own statement of whether its projections agree."""
    violations: list[dict[str, Any]] = []
    ledger = ledger_states(body.get("stage_timeline"))
    clinical = {
        str(row.get("id")): str(row.get("state"))
        for row in body.get("clinical_stages") or ()
        if isinstance(row, Mapping)
    }
    for stage, observed in sorted(ledger.items()):
        if observed in {"failed", "unknown"} and clinical.get(stage) in _DONE:
            violations.append(_violation(
                "model_stage_done_without_completed_call", ["stage_timeline", "clinical_stages"],
                stage=stage, stage_timeline=observed, clinical_stages=clinical.get(stage)))
        if observed == "complete" and clinical.get(stage) in {"failed", "stopped", "skipped"}:
            violations.append(_violation(
                "completed_call_reported_not_done", ["stage_timeline", "clinical_stages"],
                stage=stage, stage_timeline=observed, clinical_stages=clinical.get(stage)))

    terminal = body.get("liveness") == _TERMINAL_LIVENESS
    phases = {
        str(row.get("id")): str(row.get("state"))
        for row in body.get("phases") or ()
        if isinstance(row, Mapping)
    }
    # A clinical hold (needs_clinician_input) or a cancel keeps its later phases
    # pending by contract (progress_steps.phases_for): the run can continue.
    if terminal and body.get("status") in _SETTLED:
        pending = sorted(phase for phase, state in phases.items() if state in {"pending", "active"})
        if pending:
            violations.append(_violation(
                "terminal_job_phase_not_settled", ["liveness", "phases"], phases=pending))
        open_stages = sorted(stage for stage, state in clinical.items() if state == "active")
        if open_stages:
            violations.append(_violation(
                "terminal_job_stage_still_active", ["liveness", "status", "clinical_stages"],
                stages=open_stages))
        if ledger.get("verify_complete_artifact") == "complete" and phases.get("verifying") not in _DONE:
            violations.append(_violation(
                "verify_completed_phase_not_done", ["stage_timeline", "phases"],
                phases_verifying=phases.get("verifying")))

    completion = body.get("generation_completion") if isinstance(body.get("generation_completion"), Mapping) else {}
    result = body.get("result") if isinstance(body.get("result"), Mapping) else {}
    meta = result.get("__meta") if isinstance(result.get("__meta"), Mapping) else {}
    presentation = meta.get("presentation") if isinstance(meta.get("presentation"), Mapping) else {}
    completed_states = completion.get("locale_states") if isinstance(completion.get("locale_states"), Mapping) else {}
    presented_states = (presentation.get("locale_states")
                        if isinstance(presentation.get("locale_states"), Mapping) else {})
    if completed_states and presented_states:
        disagree = sorted(
            lang for lang in set(completed_states) | set(presented_states)
            if (completed_states.get(lang) == "READY") != (presented_states.get(lang) == "READY")
        )
        if disagree:
            violations.append(_violation(
                "language_readiness_disagrees", ["generation_completion", "result.__meta.presentation"],
                languages=disagree,
                generation_completion={lang: completed_states.get(lang) for lang in disagree},
                presentation={lang: presented_states.get(lang) for lang in disagree}))
    if presentation.get("view_state") == "READY" and completion.get("plan_available") is False:
        violations.append(_violation(
            "ready_view_without_plan", ["result.__meta.presentation", "generation_completion"]))

    condition = body.get("condition") if isinstance(body.get("condition"), Mapping) else {}
    recovery = condition.get("dispatch_recovery") if isinstance(condition.get("dispatch_recovery"), Mapping) else {}
    if terminal and recovery.get("owner_action") == "operator_reconciliation" and condition.get("recorded_pending_calls") == 0:
        violations.append(_violation(
            "terminal_job_requests_reconciliation_with_no_pending_call", ["liveness", "condition"],
            checkpoint_pending_calls=recovery.get("checkpoint_pending_calls")))

    # A vendor other than the configured one served this job: the body must
    # say why (provider_selection.py), or the substitution is silent.
    from app.features.plan_generation.infrastructure.provider_selection import check_selection

    violations.extend(check_selection(body.get("provider_selection")))

    return {"contract_version": CONTRACT_VERSION, "consistent": not violations, "violations": violations}
