"""THE POST-JOB WATCHDOG'S DURABLE RECORD (owner directive 2026-10-16 §3-§5).

`audit_job` loads ONE terminal job's own persisted records (the job row, its
events, its call ledger, the registry identities, the evidence pack it kept,
the four presentations it serves), grades them with the pure
`application.watchdog.audit`, and writes the verdict as ONE durable
`watchdog_audit` event plus a summary under `result_json.__meta.watchdog`
so the approval gate (approval_readiness.WATCHDOG_BLOCK) and the job read
see the same record. Idempotent: a job audited after its terminal write is
not audited again unless `force=True` (the reconciliation of a missed event
is the bounded `reconcile` below; no polling loop of its own).

Nothing here calls a provider, regenerates anything or writes clinical text
into the event: evidence is JSON paths, ids, codes and counts.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from app.features.plan_generation.application.watchdog import EVENT_TYPE, audit

logger = logging.getLogger(__name__)

# Generation-terminal: a job claimed for approval before its audit is still audited.
TERMINAL_STATUSES = ("succeeded", "failed", "needs_clinician_input", "cancelled", "approving", "approved", "rejected")
NON_ENGLISH = ("ru", "uz", "uz-cyrl")


def latest_audit(events: Iterable[Any]) -> dict[str, Any] | None:
    """The last recorded watchdog verdict of the job, as the job read serves it."""
    found: dict[str, Any] | None = None
    for event in events:
        if getattr(event, "event_type", None) == EVENT_TYPE and isinstance(getattr(event, "meta", None), Mapping):
            found = dict(event.meta)
    return found


def summary_of(report: Mapping[str, Any]) -> dict[str, Any]:
    """What `__meta.watchdog` holds: the release verdict and the blocking checks, never the prose."""
    blocking = sorted({str(v.get("check")) for v in report.get("verdicts") or [] if v.get("severity") == "BLOCK"})
    return {"contract_version": report.get("contract_version"), "audited_at": report.get("audited_at"),
            "release": report.get("release"), "blocking": int(report.get("blocking") or 0),
            "attention": int(report.get("attention") or 0), "checks": blocking,
            "issue_keys": list(report.get("issue_keys") or [])}


def _evidence_ids(result: Mapping[str, Any]) -> set[str] | None:
    """Every evidence id the job kept in an `evidence_pack` anywhere in its result; None when it kept none."""
    found: set[str] = set()
    seen_pack = False

    def walk(node: Any) -> None:
        nonlocal seen_pack
        if isinstance(node, dict):
            pack = node.get("evidence_pack")
            if isinstance(pack, list):
                seen_pack = True
                for item in pack:
                    if isinstance(item, dict):
                        for key in ("evidence_id", "pmid"):
                            if item.get(key):
                                found.add(str(item[key]))
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(result)
    return found if seen_pack else None


def _registry_ids(db: Any) -> set[str] | None:
    try:
        from app.models.exercise_library import ExerciseLibrary

        return {str(row[0]) for row in db.query(ExerciseLibrary.exercise_id).all()}
    except Exception:  # noqa: BLE001 - a registry the audit cannot read is a stated gap, not a verdict
        logger.warning("watchdog_registry_unreadable")
        db.rollback()
        return None


def _ledger_rows(db: Any, job_id: str) -> list[dict[str, Any]]:
    from app.models.plan_generation_call import PlanGenerationCall as C

    rows = (db.query(C.id, C.stage, C.outcome, C.provider, C.model, C.prompt_sha, C.attempt_no,
                     C.reasoning_effort, C.deadline_s, C.latency_ms, C.output_tokens, C.error_class, C.provider_observation_json)
            .filter(C.job_id == job_id).order_by(C.id).all())
    out = []
    for row in rows:
        d = dict(row._mapping)
        obs = d.pop("provider_observation_json", None) or {}
        d["stream_output_chars"] = obs.get("stream_output_chars") if isinstance(obs, dict) else None
        d["stream_first_delta_ms"] = obs.get("stream_first_delta_ms") if isinstance(obs, dict) else None
        d["usage_basis"] = obs.get("usage_basis") if isinstance(obs, dict) else None
        out.append(d)
    return out


def _master_plan(result: Mapping[str, Any]) -> dict[str, Any] | None:
    """The canonical English plan the contract holds (clinical_master.plan), or None."""
    from app.features.plan_generation.application.presentation_authority import active_contract

    contract = active_contract(dict(result))
    if contract is None:
        return None
    master = contract[0]
    plan = master.get("plan") if isinstance(master, dict) else None
    return plan if isinstance(plan, dict) else None


def _master_and_presentations(result: Mapping[str, Any]) -> tuple[dict[str, str] | None, dict[str, dict[str, str]]]:
    """The English master's authored texts by path and each locale's `text_by_path`
    (presentation_authority.active_contract): the stored body is the presented view
    in the requested language, so the master is read from the contract, never from
    the body (Fable audit 2026-10-16, finding 1)."""
    from app.features.plan_generation.application.plan_presentations import _authored_texts
    from app.features.plan_generation.application.presentation_authority import active_contract

    contract = active_contract(dict(result))
    if contract is None:
        return None, {}
    master, views = contract
    try:
        master_texts = dict(_authored_texts(master))
    except Exception:  # noqa: BLE001 - an invalid master is W-07's business (self_check)
        return None, {}
    texts: dict[str, dict[str, str]] = {}
    rows = views.get("presentations") if isinstance(views, dict) and isinstance(views.get("presentations"), dict) else {}
    for lang in NON_ENGLISH:
        row = rows.get(lang)
        if isinstance(row, dict) and isinstance(row.get("text_by_path"), dict):
            texts[lang] = {str(k): v for k, v in row["text_by_path"].items() if isinstance(v, str)}
    return master_texts, texts


def audit_inputs(db: Any, row: Any) -> dict[str, Any]:
    """The pure audit's arguments, built from the row and its durable neighbours."""
    from app.features.plan_generation.application.call_ledger import NEVER_SENT_OUTCOMES
    from app.features.plan_generation.application.dispatch_budget import physical_call_cap
    from app.features.plan_generation.application.generation_completion import generation_completion
    from app.features.plan_generation.application.generation_condition import MANUAL_RETRY_EVENT
    from app.features.plan_generation.application.generation_timing import generation_timing
    from app.features.plan_generation.application.job_truth import reconcile_clinical_stages
    from app.features.plan_generation.infrastructure.clinical_stages import _projection_events, clinical_stages
    from app.features.plan_generation.infrastructure.provider_selection import latest_selection
    from app.features.plan_generation.infrastructure.stage_timeline import stage_timeline_from_rows, stage_timeline_rows

    result = row.result_json if isinstance(row.result_json, dict) else {}
    events = _projection_events(db, row.id)
    completion = generation_completion(result)
    # The same projections the job read serves, so W-07 (job_truth.self_check)
    # judges the record the doctor sees: the ledger timeline and the clinical
    # stages reconciled against it. `phases`/`condition` need the attempt's call
    # floor and dispatch recovery, which the read computes per request; their
    # self_check rules are not evaluated here (stated gap).
    try:
        from app.features.plan_generation.domain.progress_steps import phases_for
        from app.features.plan_generation.jobs.ai_service_wait import latest_wait_floor

        ledger = stage_timeline_rows(db, job_id=row.id)
        stage_timeline = stage_timeline_from_rows(ledger, job_status=row.status, workflow_started_at=row.created_at, workflow_ended_at=row.completed_at)
        episode = stage_timeline_from_rows(ledger, job_status=row.status, after_call_id=latest_wait_floor(db, row.id),
                                           workflow_started_at=row.created_at, workflow_ended_at=row.completed_at)
        clinical = reconcile_clinical_stages(clinical_stages(db, row.id, events=events), stage_timeline, outcome=row.outcome, status=row.status)
        phases = phases_for(row.progress_step, row.status, episode, outcome=row.outcome, job_timeline=stage_timeline)
    except Exception:  # noqa: BLE001 - a projection the audit cannot build is a stated gap
        logger.warning("watchdog_projection_unavailable job_id=%s", row.id, exc_info=True)
        stage_timeline, clinical, phases = [], [], []
    timing_events = [{key: getattr(e, key) for key in ("id", "at", "event_type", "from_state", "to_state")} for e in events]
    timing = generation_timing(
        created_at=row.created_at, completed_at=row.completed_at, status=row.status, events=timing_events,
        manual_retry_event=MANUAL_RETRY_EVENT, machine_generation_complete=completion.get("initial_generation_complete"),
        outcome=row.outcome,
    )
    body = {
        "job_id": row.id, "status": row.status, "outcome": row.outcome, "result": result,
        "generation_completion": completion, "timing": timing, "stage_usage": row.stage_usage_json or {},
        "provider_selection": latest_selection(events), "liveness": "terminal",
        "stage_timeline": stage_timeline, "clinical_stages": clinical, "phases": phases,
        "engine_commit": getattr(row, "engine_commit", None), "image_id": getattr(row, "image_id", None),
    }
    master_texts, presentations = _master_and_presentations(result)
    return {
        "body": body, "registry_ids": _registry_ids(db), "evidence_ids": _evidence_ids(result),
        "presentations": presentations, "master_texts": master_texts, "ledger_rows": _ledger_rows(db, row.id),
        "events": [{"event_type": e.event_type, "at": e.at} for e in events],
        "physical_call_cap": physical_call_cap(None), "never_sent_outcomes": set(NEVER_SENT_OUTCOMES), "_events": events,
        "master_plan": _master_plan(result),
    }


def _already_audited(events: Iterable[Any], completed_at: datetime | None) -> bool:
    for event in events:
        if getattr(event, "event_type", None) != EVENT_TYPE:
            continue
        at = getattr(event, "at", None)
        if completed_at is None or at is None:
            return True
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        reference = completed_at if completed_at.tzinfo else completed_at.replace(tzinfo=timezone.utc)
        if at >= reference:
            return True
    return False


def audit_job(db: Any, job_id: str, *, force: bool = False, source: str = "worker", require_claim: bool = False) -> dict[str, Any] | None:
    """Audit one terminal job and persist the verdict. Returns the report, the
    existing one when the job was audited already, or None when the job is
    not terminal (nothing to audit yet), does not exist, or - with
    `require_claim` - is no longer this worker's (A-DUR-10: a displaced worker
    that wakes after losing the job writes nothing; the claim is read FOR SHARE
    in this transaction, so it cannot go stale before the commit)."""
    from app.features.plan_generation.infrastructure.job_repo import claim_is_current
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    if require_claim and not claim_is_current(db, job_id=job_id, statuses=None):
        db.rollback()
        logger.warning("plan_v2_watchdog_fenced_out job_id=%s", job_id)
        return None
    # No row lock here: candidate 1203a047 held the job row FOR UPDATE for the
    # audit and the release gate's A-DUR-10 went red (green without it on
    # dfe3dffa; the owner's own writes queue behind that lock). Two sweeps
    # auditing one job 130 ms apart write two equal events; the read serves the
    # last, and `_already_audited` stops the next pass. Accepted and stated.
    row = db.query(PlanGenerationJob).filter(PlanGenerationJob.id == job_id).first()
    if row is None or row.status not in TERMINAL_STATUSES:
        return None
    # The revision the audit grades is fixed BEFORE the inputs are read: the ORM
    # row refreshes on a later commit, and a summary must never land on a
    # revision the audit did not grade.
    graded_revision, graded_status, graded_attempt = int(row.edit_count or 0), row.status, row.attempt_count
    inputs = audit_inputs(db, row)
    events = inputs.pop("_events")
    if not force and _already_audited(events, row.completed_at):
        return latest_audit(events)
    body = inputs.pop("body")
    report = audit(body, **inputs)
    report["source"] = source
    report["revision"] = graded_revision
    report["gaps"] = sorted(
        gap for gap, missing in (("registry_ids", inputs["registry_ids"] is None),
                                 ("evidence_ids", inputs["evidence_ids"] is None),
                                 ("presentations", not inputs["presentations"]),
                                 ("master_texts", inputs["master_texts"] is None),
                                 ("master_plan", inputs["master_plan"] is None),
                                 ("stage_projections", not body.get("stage_timeline"))) if missing
    )
    # One transaction: the event and the summary the approval gate reads. The
    # row is re-read under its lock so a concurrent writer of result_json (a
    # presentation refresh, an edit) is serialized, never clobbered; the summary
    # is written only onto the revision the audit graded (edit_count), whatever
    # the status became meanwhile (a claim to `approving` does not lose it).
    fresh = db.get(PlanGenerationJob, job_id)
    if fresh is not None:
        # SELECT ... FOR UPDATE and a refresh: the identity map may hold the row as
        # it was before another writer's commit (expire_on_commit is not assumed).
        db.refresh(fresh, with_for_update=True)
    report["summary_written"] = False
    if fresh is not None and isinstance(fresh.result_json, dict) and int(fresh.edit_count or 0) == report["revision"]:
        fresh.result_json = {**fresh.result_json, "__meta": {**(fresh.result_json.get("__meta") or {}), "watchdog": summary_of(report)}}
        report["summary_written"] = True
    db.add(PlanGenerationEvent(job_id=job_id, from_state=graded_status, to_state=graded_status, event_type=EVENT_TYPE,
                               attempt=graded_attempt, meta=report))
    db.commit()
    logger.log(logging.ERROR if report["release"] == "BLOCK" else logging.INFO,
               "plan_v2_watchdog job_id=%s status=%s outcome=%s release=%s blocking=%d attention=%d issue_keys=%s gaps=%s source=%s",
               job_id, graded_status, row.outcome, report["release"], report["blocking"], report["attention"],
               ",".join(report["issue_keys"]), ",".join(report["gaps"]), source)
    return report


def unaudited_terminal_jobs(db: Any, *, since: datetime, limit: int = 50) -> list[str]:
    """Terminal jobs completed since `since` with no watchdog event after their completion (missed events)."""
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    rows = (db.query(PlanGenerationJob.id, PlanGenerationJob.completed_at)
            .filter(PlanGenerationJob.status.in_(TERMINAL_STATUSES), PlanGenerationJob.completed_at >= since)
            .order_by(PlanGenerationJob.completed_at.desc()).limit(limit * 4).all())
    if not rows:
        return []
    ids = [r[0] for r in rows]
    audited: dict[str, datetime] = {}
    for job_id, at in (db.query(PlanGenerationEvent.job_id, PlanGenerationEvent.at)
                       .filter(PlanGenerationEvent.job_id.in_(ids), PlanGenerationEvent.event_type == EVENT_TYPE).all()):
        audited[job_id] = max(audited.get(job_id, at), at)
    out: list[str] = []
    for job_id, completed_at in rows:
        at = audited.get(job_id)
        if at is None or (completed_at is not None and _before(at, completed_at)):
            out.append(job_id)
        if len(out) >= limit:
            break
    return out


def _before(at: datetime, completed_at: datetime) -> bool:
    at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    completed_at = completed_at if completed_at.tzinfo else completed_at.replace(tzinfo=timezone.utc)
    return at < completed_at


def reconcile(db: Any = None, *, since: datetime | None = None, limit: int = 25) -> list[str]:
    """Bounded reconciliation of missed audits (directive §5): audits at most
    `limit` terminal jobs that finished since `since` (default 24 h) and carry no
    audit. Returns the job ids audited.

    Runs in a session of its OWN unless one is given: an audit commits, and a
    commit on a caller's session (the worker's stuck-job sweep) would persist
    whatever that caller had staged and not committed - the usage replay's rows,
    measured in the full gate as A-DUR-10's extra llm_usage_logs row.
    """
    since = since or datetime.now(timezone.utc) - timedelta(hours=24)
    own = db is None
    if own:
        from app.db.database import SessionLocal

        db = SessionLocal()
    audited: list[str] = []
    try:
        for job_id in unaudited_terminal_jobs(db, since=since, limit=limit):
            try:
                if audit_job(db, job_id, source="reconcile") is not None:
                    audited.append(job_id)
            except Exception:  # noqa: BLE001 - one bad row must not stop the rest
                db.rollback()
                logger.exception("plan_v2_watchdog_reconcile_failed job_id=%s", job_id)
    finally:
        if own:
            db.close()
    return audited
