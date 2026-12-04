"""One correlated condition record per generation request, and its invariants.

WHY THIS EXISTS
---------------
Every defect this system has shipped was found by accident. The 3-logical-call
contract was violated by 11 physical calls for months and nothing said so; the
claim graph rejected a Literal enum twice, a year apart, and both times a human
read a stack trace to find it; a plan was approved and then refused delivery,
and that only surfaced because someone clicked the button.

A green test suite did not catch any of them, because the suite asserts on
fixtures and the failures live in the correlation between a job row, a usage
ledger, an event ledger and a plan row. Nothing ever put those four things side
by side and asked whether they agreed.

So the system now states its own condition for every generation, computed
ENTIRELY FROM DURABLE STATE, and the invariants below are assertions rather
than hopes. `violations` is non-empty exactly when something that must never
happen has happened. A test, a probe, an operator or a CI gate can all ask the
same question and get the same answer.

Two rules govern what may live here:

1. DURABLE STATE ONLY. Everything is derived from rows that survive a restart:
   plan_generation_jobs, llm_usage_logs, plan_generation_calls,
   plan_generation_events, rehab_plans. Nothing is read from in-process
   memory, because a condition that disappears when a worker recycles is not
   evidence.
2. REPORTED UNCONDITIONALLY, INCLUDING THE ZEROS. A key that vanishes when the
   news is good is not instrumentation -- the same rule main.py already applies
   to `assignment_guard` and `rls`.
"""

from __future__ import annotations

import json
from bisect import bisect_left
from collections import Counter
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

# The mandated architecture (program contract C1). Every physical provider
# request is owned by exactly one of three logical calls. The bounded repair is
# layer 3 acting on its own rejections, never a layer. Anything else is, by
# definition, a hidden semantic layer.
LOGICAL_CALL_1 = "understanding"  # patient context + acute safety + evidence needs
LOGICAL_CALL_2 = "authoring"  # the complete individualised grounded plan
LOGICAL_CALL_3 = "verification"  # independent verification + <=1 bounded repair

STAGE_OWNER: dict[str, str] = {
    "assess_patient_context": LOGICAL_CALL_1,
    "author_grounded_rehabilitation_plan": LOGICAL_CALL_2,
    "verify_complete_artifact": LOGICAL_CALL_3,
    "repair_rejected_artifact_paths": LOGICAL_CALL_3,
    "recheck_repaired_artifact_paths": LOGICAL_CALL_3,
}
REPAIR_STAGE = "repair_rejected_artifact_paths"

# One COMPLETED physical request per logical call...
MAX_PHYSICAL_PER_LOGICAL_CALL = 1
# ...except verification, which splits into batches only when one call cannot
# hold the claims (candidate_pipeline._verify: MAX_VERIFY_BATCH claims a call).
# ponytail: a fixed allowance, because the claim count lives only in the
# encrypted result; a plan over 2 x MAX_VERIFY_BATCH claims is flagged, not blocked.
MAX_VERIFICATION_BATCHES = 2
# A bounded repair means ONE. The mandate's words.
MAX_BOUNDED_REPAIRS = 1
# C2: at most one technical retry per stage, and a retry follows a FAILED row.
MAX_TECHNICAL_RETRIES_PER_STAGE = 1
# The whole job includes retries, bounded repair and its independent recheck.
from app.features.plan_generation.application.dispatch_budget import (
    MAX_PHYSICAL_CALLS_PER_JOB as PHYSICAL_CALL_HARD_CAP,
)

# C2 counts within one generation EPISODE (ruling 2026-09-12). A doctor's retry
# (C5) opens a new one: its manual_retry event records the job's highest
# plan_generation_calls.id at that moment, and the episode's calls are the rows
# above that floor. A crash resume, a re-claim or a requeue stays in its
# episode. Durable, never timing. job_repo.requeue_for_manual_retry writes the
# floor for episode diagnostics. The dispatch cap remains whole-job.
MANUAL_RETRY_EVENT = "manual_retry"
CALL_FLOOR_KEY = "call_floor"


def _rows(db: Session, sql: str, **params: Any) -> list[dict]:
    return [dict(r._mapping) for r in db.execute(text(sql) if isinstance(sql, str) else sql, params)]


def _meta(value: Any) -> dict:
    """An event's JSON meta: PostgreSQL returns a dict, SQLite the JSON text."""
    return (json.loads(value) if isinstance(value, str) else value) or {}


def episode_call_floors(db: Session, job_id: str) -> list[int]:
    """The call floor each manual retry of this job recorded, oldest first."""
    rows = _rows(
        db,
        "SELECT meta FROM plan_generation_events "
        "WHERE job_id = :jid AND event_type = :event ORDER BY id",
        jid=job_id,
        event=MANUAL_RETRY_EVENT,
    )
    return [int(_meta(row["meta"]).get(CALL_FLOOR_KEY) or 0) for row in rows]


def _technical_retries(calls: list[dict]) -> dict[str, int]:
    """Technical retries by stage among one episode's calls, in ledger order.

    A technical retry is a call whose (stage, REQUEST) previously failed in the
    same episode and has not since succeeded (C2). The fresh dispatch a C5
    retry gives the failed layer opens a new episode, so it is not one.
    REQUEST identity is `plan_generation_calls.prompt_sha`, joined in by the
    caller: `call_recorder.py` sets `llm_usage_logs.physical_call_id` from the
    pending `plan_generation_calls` row it wrote, and stamps that row's
    `prompt_sha` on every insert. A retry keeps its prompt_sha --
    `recovery_request` keeps the tier and changes only `max_output_tokens`,
    `deadline_s` and `force_tool`, none of which `prompt_sha` hashes, and the
    first dispatch passes through the same `lossless_request` -- so
    the SAME request re-dispatched after a failure carries the SAME hash,
    and a concurrent SIBLING batch (a different request) never does.

    TIMING cannot stand in for this. It assumes `created_at` is when the
    call returned, and no production write path stores that: the worker's
    own audit (`_record_generation_usage`) writes every row at job end with
    no `occurred_at`, so `created_at` is insert time; reconciliation then
    upserts `occurred_at=started_at` (dispatch time). Neither is completion
    order, so a timing rule silently stopped counting any retry, on every
    stage, in the worker's own audit (RC-11 fix round 2, re-review S1-S3).

    A row with no linked `plan_generation_calls` row (no `physical_call_id`,
    reported as `uncorrelated_physical_calls`) has no request identity to key
    on; it falls back to stage ADJACENCY -- correct because it is exactly the
    pre-concurrency-era shape (one call in flight for that stage at a time),
    never timing.
    """
    retries: dict[str, int] = {}
    failed_requests: set[tuple[str, str]] = set()
    last_failed: dict[str, bool] = {}
    for c in calls:
        stage = c["stage"] or "<null>"
        if c.get("prompt_sha"):
            key = (stage, c["prompt_sha"])
            is_retry = key in failed_requests
            (failed_requests.discard if c["success"] else failed_requests.add)(key)
        else:  # no physical_call_id: already reported as uncorrelated_physical_calls
            is_retry = bool(last_failed.get(stage))
        last_failed[stage] = not c["success"]
        if is_retry:
            retries[stage] = retries.get(stage, 0) + 1
    return retries


def generation_condition(db: Session, job_id: str) -> dict[str, Any]:
    """The correlated condition of ONE generation, from durable state alone.

    Returns the identity freeze, the physical/logical call ledger, the evidence
    and registry state, the persistence state, and `violations` -- the list of
    invariants this generation broke. An empty `violations` is the only
    acceptable terminal condition.
    """
    from app.core.encryption import EncryptedJSON

    job = _rows(
        db,
        text("""
        SELECT id, doctor_id, clinic_id, patient_id, status, progress_step,
               error_code, failure_class, episode_id, attempt_index,
               attempt_count, worker_id, plan_id, approved_at,
               input_tokens, output_tokens, cache_read_tokens,
               estimated_cost_usd, model, trace_id, request_hash,
               created_at, started_at, completed_at, candidate_checkpoint_json,
               (SELECT count(*) FROM plan_generation_calls c
                 WHERE c.job_id = plan_generation_jobs.id AND c.outcome = 'pending') AS pending_receipts
          FROM plan_generation_jobs
         WHERE id = :jid
        """).columns(candidate_checkpoint_json=EncryptedJSON()),
        jid=job_id,
    )
    if not job:
        return {"job_id": job_id, "found": False, "violations": ["job_row_missing"]}
    j = job[0]
    from types import SimpleNamespace
    from .dispatch_recovery_condition import dispatch_recovery_condition, checkpoint_observation
    checkpoint = j.get("candidate_checkpoint_json")
    reconciled = False
    historically_settled = False
    disposition = None
    from datetime import datetime, timezone
    from app.features.plan_generation.infrastructure.unresolved_dispatch import (
        TERMINAL_STATUSES,
        UNRESOLVED_CODES,
        dispatch_disposition,
        has_uncertain_checkpoint,
    )
    if j["status"] in TERMINAL_STATUSES:
        disposition = dispatch_disposition(db, SimpleNamespace(**j))
    if j["status"] in TERMINAL_STATUSES and (
        (j["error_code"] or "").strip().upper() in UNRESOLVED_CODES
        or has_uncertain_checkpoint(checkpoint)
    ):
        from app.features.plan_generation.infrastructure.historical_settlement import is_historically_settled
        historically_settled = is_historically_settled(db, SimpleNamespace(**j))
    if j["status"] == "failed" and checkpoint_observation(checkpoint)["checkpoint_pending_calls"]:
        from app.features.plan_generation.infrastructure.candidate_checkpoint import recoverable_pending_document
        reconciled = recoverable_pending_document(db, SimpleNamespace(**j)) is not None
    in_flight_until = disposition.in_flight_until if disposition else None
    dispatch_recovery = dispatch_recovery_condition(
        checkpoint=checkpoint, status=j["status"], error_code=j["error_code"],
        reconciled=reconciled, pending_receipts=j.get("pending_receipts"),
        historically_settled=historically_settled,
        abandoned=bool(disposition and disposition.abandoned(datetime.now(timezone.utc))),
        not_dispatched=bool(disposition and disposition.not_dispatched()),
        in_flight_until=in_flight_until.isoformat() if in_flight_until else None,
    )

    calls = _rows(
        db,
        """
        SELECT u.stage, u.provider, u.model, u.attempt_no, u.physical_call_id, u.success,
               u.input_tokens, u.output_tokens, u.latency_ms, u.estimated_cost_usd,
               u.failover_chain, u.outcome, u.created_at, c.prompt_sha
          FROM llm_usage_logs u
          LEFT JOIN plan_generation_calls c ON c.id = u.physical_call_id
         WHERE u.job_id = :jid
         ORDER BY u.created_at, u.id
        """,
        jid=job_id,
    )

    by_logical: dict[str, int] = {LOGICAL_CALL_1: 0, LOGICAL_CALL_2: 0, LOGICAL_CALL_3: 0}
    by_stage: dict[str, int] = {}
    completed_by_stage: dict[str, int] = {}
    failed_by_stage: dict[str, int] = {}
    unowned: set[str] = set()
    for c in calls:
        stage = c["stage"] or "<null>"
        by_stage[stage] = by_stage.get(stage, 0) + 1
        bucket = completed_by_stage if c["success"] else failed_by_stage
        bucket[stage] = bucket.get(stage, 0) + 1
        owner = STAGE_OWNER.get(stage)
        if owner is None:
            unowned.add(stage)
        else:
            by_logical[owner] += 1

    failed_calls = [c for c in calls if not c["success"]]
    # A physical call with no physical_call_id predates per-call identity, so it
    # cannot be correlated. Report it rather than counting it as clean.
    uncorrelated = [c for c in calls if not c.get("physical_call_id")]
    repairs = completed_by_stage.get(REPAIR_STAGE, 0)

    events = _rows(
        db,
        """
        SELECT id, at, event_type, from_state, to_state, meta
          FROM plan_generation_events
         WHERE job_id = :jid
         ORDER BY id
        """,
        jid=job_id,
    )
    workers = {w for e in events if (w := _meta(e["meta"]).get("worker_id"))}

    plan_rows = (
        _rows(
            db,
            "SELECT id, patient_id, clinic_id, status, is_approved, is_current_version, "
            "version_number FROM rehab_plans WHERE id = :pid",
            pid=j["plan_id"],
        )
        if j["plan_id"]
        else []
    )

    from .generation_timing import generation_timing
    timing = generation_timing(
        created_at=j["created_at"], completed_at=j["completed_at"],
        status=j["status"], events=events, manual_retry_event=MANUAL_RETRY_EVENT,
    )
    total_s = timing["run_seconds"]
    llm_s = sum((c["latency_ms"] or 0) for c in calls) / 1000.0

    violations: list[str] = []

    # --- THE CONTRACT (C1, C2) ---------------------------------------------
    # Every rule checks one episode at a time (see CALL_FLOOR_KEY); the counts
    # and spend this record reports stay whole-job.
    floors = sorted(episode_call_floors(db, job_id))
    episodes: list[list[dict]] = [[] for _ in range(len(floors) + 1)]
    for c in calls:
        # A row with no physical_call_id cannot be placed; it counts in the first.
        episodes[bisect_left(floors, c["physical_call_id"] or 0)].append(c)
    allowance = {
        "assess_patient_context": (LOGICAL_CALL_1, MAX_PHYSICAL_PER_LOGICAL_CALL),
        "author_grounded_rehabilitation_plan": (LOGICAL_CALL_2, MAX_PHYSICAL_PER_LOGICAL_CALL),
        "verify_complete_artifact": (LOGICAL_CALL_3, MAX_VERIFICATION_BATCHES),
        "recheck_repaired_artifact_paths": (LOGICAL_CALL_3, 1),
    }
    exceeded: list[str] = []
    unbounded: list[str] = []
    over_retried: list[str] = []
    over_cap: list[str] = []
    retries_by_stage: dict[str, int] = {}
    for episode in episodes:
        completed = Counter(c["stage"] for c in episode if c["success"])
        for stage, (logical, limit) in allowance.items():
            if completed[stage] > limit:
                exceeded.append(f"logical_call_exceeded:{logical}={completed[stage]}>{limit}")
        if completed[REPAIR_STAGE] > MAX_BOUNDED_REPAIRS:
            unbounded.append(f"unbounded_repair:{completed[REPAIR_STAGE]}>{MAX_BOUNDED_REPAIRS}")
        for stage, n in sorted(_technical_retries(episode).items()):
            if n > MAX_TECHNICAL_RETRIES_PER_STAGE:
                over_retried.append(f"retry_exceeded:{stage}={n}>{MAX_TECHNICAL_RETRIES_PER_STAGE}")
            retries_by_stage[stage] = retries_by_stage.get(stage, 0) + n
    if len(calls) > PHYSICAL_CALL_HARD_CAP:
        over_cap.append(f"call_cap_exceeded:{len(calls)}>{PHYSICAL_CALL_HARD_CAP}")
    violations.extend(exceeded)
    if unowned:
        violations.append("hidden_semantic_layer:" + ",".join(sorted(unowned)))
    violations.extend(unbounded + over_retried)
    if retries_by_stage:
        violations.append(f"technical_retry:{sum(retries_by_stage.values())}")
    violations.extend(over_cap)

    # --- OWNERSHIP AND LINEAGE --------------------------------------------
    # Per episode too: a doctor's retry may be claimed by the other instance.
    owners: list[set[str]] = [set()]
    for e in events:
        if e["event_type"] == MANUAL_RETRY_EVENT:
            owners.append(set())
        if worker := _meta(e["meta"]).get("worker_id"):
            owners[-1].add(worker)
    for episode_workers in owners:
        if len(episode_workers) > 1:
            violations.append("multiple_workers:" + ",".join(sorted(episode_workers)))
    if j["status"] == "succeeded" and j["episode_id"] is None:
        violations.append("no_authoritative_episode")
    for p in plan_rows:
        if p["patient_id"] != j["patient_id"]:
            violations.append("cross_patient_plan_link")
        if p["clinic_id"] != j["clinic_id"]:
            violations.append("cross_tenant_plan_link")

    # --- PAID WASTE --------------------------------------------------------
    if failed_calls:
        wasted = sum(float(c["estimated_cost_usd"] or 0) for c in failed_calls)
        violations.append(f"failed_paid_calls:{len(failed_calls)}:${wasted:.4f}")
    if uncorrelated:
        violations.append(f"uncorrelated_physical_calls:{len(uncorrelated)}")

    # --- TERMINAL COHERENCE ------------------------------------------------
    # A terminal status must agree with what was actually persisted. These are
    # the states that let a doctor stare at "in progress" for eleven minutes, or
    # approve a plan that no patient can ever receive.
    if j["status"] == "succeeded" and (j["completed_at"] is None or j["started_at"] is None):
        violations.append("succeeded_without_completion_timestamp")
    if j["approved_at"] and not j["plan_id"]:
        violations.append("approved_without_plan_row")
    if j["plan_id"] and not plan_rows:
        violations.append("plan_id_points_at_missing_plan")

    return {
        "contract_version": "generation-condition/2.0.0",
        "dispatch_recovery": dispatch_recovery,
        "found": True,
        "identity": {
            "job_id": j["id"],
            "episode_id": j["episode_id"],
            "attempt_index": j["attempt_index"],
            "attempt_count": j["attempt_count"],
            "trace_id": j["trace_id"],
            "request_hash": j["request_hash"],
            "clinic_id": j["clinic_id"],
            "doctor_id": j["doctor_id"],
            "patient_id": j["patient_id"],
            "worker_id": j["worker_id"],
            "plan_id": j["plan_id"],
            "model": j["model"],
        },
        "state": {
            "status": j["status"],
            "progress_step": j["progress_step"],
            "error_code": j["error_code"],
            "failure_class": j["failure_class"],
            "approved_at": str(j["approved_at"]) if j["approved_at"] else None,
        },
        "llm": {
            "physical_calls": len(calls),
            "by_logical_call": by_logical,
            "by_stage": by_stage,
            "unowned_stages": sorted(unowned),
            "failed_calls": len(failed_calls),
            "failed_by_stage": dict(sorted(failed_by_stage.items())),
            "technical_retries_by_stage": dict(sorted(retries_by_stage.items())),
            "uncorrelated_calls": len(uncorrelated),
            "bounded_repairs": repairs,
            "input_tokens": sum((c["input_tokens"] or 0) for c in calls),
            "output_tokens": sum((c["output_tokens"] or 0) for c in calls),
            "cost_usd": round(sum(float(c["estimated_cost_usd"] or 0) for c in calls), 4),
        },
        "timing": {
            **timing,
            "llm_seconds": round(llm_s, 1),
            # >1.0 means calls overlapped; ~1.0 means the run IS the LLM time and
            # no amount of DB or infrastructure tuning will move it.
            "llm_fraction_of_run": round(llm_s / total_s, 3) if total_s else None,
        },
        "persistence": {
            "plan_rows": plan_rows,
            "event_count": len(events),
            "distinct_workers": sorted(workers),
        },
        "violations": violations,
    }
