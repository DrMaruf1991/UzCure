"""Durable refresh admission, fencing and publication for one immutable master."""

from __future__ import annotations
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import uuid
from sqlalchemy import or_
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_presentation_refresh import PlanPresentationRefresh
from app.models.plan_generation_call import PlanGenerationCall
from app.features.plan_generation.domain.errors import DomainError, JobNotFound
from app.features.plan_generation.application.presentation_authority import active_contract
from app.features.plan_generation.application.plan_presentations import (
    MASTER_CONTRACT,
    LANGUAGES,
    materialize_presentation,
    master_revision_of,
    pending_localized_edit,
)
from app.features.plan_generation.application.call_ledger import NEVER_SENT_OUTCOMES
from app.features.plan_generation.application.dispatch_budget import MAX_PRESENTATION_CALLS

REFRESH_SECONDS = 240
TERMINAL = frozenset({"succeeded", "failed", "stale", "expired"})


def _utc(value):
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def _now():
    return datetime.now(timezone.utc)


def _job(db, job_id, clinic_id, doctor_id, *, lock=False):
    query = db.query(PlanGenerationJob).filter_by(
        id=job_id, clinic_id=clinic_id, doctor_id=doctor_id
    )
    row = (query.with_for_update() if lock else query).one_or_none()
    if row is None:
        raise JobNotFound("Job not found")
    return row


def _contract(job, expected):
    contract = active_contract(job.result_json or {})
    if (
        not contract
        or contract[0].get("contract_version") != MASTER_CONTRACT
        or contract[0].get("revision") != expected
    ):
        raise DomainError(
            "The English master changed; reload before refreshing.", code="STALE_MASTER_REVISION"
        )
    master, views = contract
    # Recompute/validate the master revision, including deterministic registry bindings.
    if pending_localized_edit(master):
        # A doctor's localized edit awaiting English: nothing materializes yet,
        # but its revision still signs the plan and the pending sentences.
        if master_revision_of(master) != master.get("revision"):
            raise ValueError("master revision mismatch")
        return master, views
    materialize_presentation(master, (views.get("presentations") or {}).get("en") or {}, expected_language="en")
    return master, views


def _current(job, db):
    if job.status != "succeeded":
        return False
    if job.episode_id is not None:
        from .job_repo import _episode_still_answers_the_question

        return (
            db.query(PlanGenerationJob.id)
            .filter(PlanGenerationJob.id == job.id, _episode_still_answers_the_question())
            .first()
            is not None
        )
    return True


def _settle_stale_or_expired(row, job, db):
    if row.status in TERMINAL:
        return False
    if _utc(row.deadline_at) <= _now():
        row.status = "expired"
        row.error_code = "PRESENTATION_REFRESH_EXPIRED"
    else:
        try:
            _contract(job, row.master_revision)
            current = _current(job, db)
        except (DomainError, ValueError, KeyError, TypeError):
            current = False
        if current:
            return False
        row.status = "stale"
        row.error_code = "STALE_MASTER_REVISION"
    row.completed_at = _now()
    return True


def _public(db, row):
    calls = (
        db.query(PlanGenerationCall.outcome, PlanGenerationCall.estimated_cost_usd)
        .filter_by(job_id=row.job_id, refresh_id=row.id)
        .all()
    )
    counted = [call for call in calls if call.outcome not in NEVER_SENT_OUTCOMES]
    # Failed/cancelled rows may carry conservative wire reservations rather than
    # provider-reported usage. Keep those in the spend fence, not a measured total.
    known = [
        call.estimated_cost_usd
        for call in counted
        if call.outcome == "completed" and call.estimated_cost_usd is not None
    ]
    return {
        "operation_id": row.id,
        "job_id": row.job_id,
        "master_revision": row.master_revision,
        "status": row.status,
        "created_at": _utc(row.created_at).isoformat(),
        "deadline_at": _utc(row.deadline_at).isoformat(),
        "completed_at": _utc(row.completed_at).isoformat() if row.completed_at else None,
        "calls_recorded": len(counted),
        "max_calls": MAX_PRESENTATION_CALLS,
        "cost_usd": float(sum(known)) if known or not counted else None,
        "cost_is_partial": any(
            c.outcome != "completed" or c.estimated_cost_usd is None for c in counted
        ),
        "error_code": row.error_code,
        "retryable": False,
    }


def enqueue_presentation_refresh(
    db, *, job_id, clinic_id, doctor_id, expected_master_revision, idempotency_key
):
    admitted_at = _now()
    if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 200:
        raise DomainError("A bounded idempotency key is required.", code="INVALID_IDEMPOTENCY_KEY")
    job = _job(db, job_id, clinic_id, doctor_id, lock=True)
    master, views = _contract(job, expected_master_revision)
    # ONE ADMISSION RULE, THE SAME ONE THE READ STATES (ASTRA-03;
    # application/presentation_refresh_eligibility.py). Only the current
    # unapproved draft refreshes. ONLY A DOCTOR'S EDIT IS REFRESHED (owner:
    # exactly three paid calls; "never add a call"): the languages of a
    # generation's own master come from its three calls (independent audit
    # IA-01), and a master with the signed generation's revision has had no
    # doctor edit, including an edit the doctor reversed. A legacy plan stored
    # without a signed master gets its first master from an edit, so it stays
    # refreshable. A master whose four languages are already current has
    # nothing to refresh, so nothing is spent on it.
    from app.features.plan_generation.application.presentation_refresh_eligibility import refresh_refusal

    refused = refresh_refusal(job.result_json or {}, job_current=_current(job, db))
    if refused is not None:
        raise DomainError(
            f"A refresh of this master is not admitted ({refused}).",
            code="PRESENTATION_REFRESH_NOT_ALLOWED",
        )
    hashed = hashlib.sha256(idempotency_key.encode()).hexdigest()
    prior = (
        db.query(PlanPresentationRefresh)
        .filter_by(job_id=job_id, idempotency_hash=hashed)
        .one_or_none()
    )
    if prior is not None and prior.master_revision != expected_master_revision:
        raise DomainError(
            "The idempotency key belongs to a different master.", code="IDEMPOTENCY_CONFLICT"
        )
    row = (
        db.query(PlanPresentationRefresh)
        .filter_by(job_id=job_id, master_revision=expected_master_revision)
        .one_or_none()
    )
    if row is None:
        if admitted_at + timedelta(seconds=REFRESH_SECONDS) <= _now():
            raise DomainError("Refresh admission expired.", code="PRESENTATION_REFRESH_EXPIRED")
        row = PlanPresentationRefresh(
            id=uuid.uuid4().hex,
            job_id=job_id,
            clinic_id=clinic_id,
            doctor_id=doctor_id,
            master_revision=expected_master_revision,
            idempotency_hash=hashed,
            status="queued",
            created_at=admitted_at,
            deadline_at=admitted_at + timedelta(seconds=REFRESH_SECONDS),
            attempt_count=0,
            master_snapshot={
                "master": deepcopy(master),
                "requested_language": views.get("requested_language", "en"),
                # The invalidated set: its verified sentences for unchanged
                # English are reused, so only changed text is sent (N3.5).
                "presentations": deepcopy(views),
            },
        )
        db.add(row)
    elif row.status in TERMINAL and _new_attestation(master, row):
        # B2: one operation per master revision (uq_presentation_refresh_master), and an attestation keeps the
        # revision. A doctor's NEW sentences for the refused language re-arm the finished operation; the same
        # sentences never run twice (no paid loop).
        row.status, row.created_at = "queued", admitted_at
        row.deadline_at = admitted_at + timedelta(seconds=REFRESH_SECONDS)
        row.attempt_count, row.claim_token, row.worker_id, row.heartbeat_at = 0, None, None, None
        row.completed_at, row.error_code, row.result_snapshot = None, None, None
        row.idempotency_hash, row.doctor_id = hashed, doctor_id
        row.master_snapshot = {"master": deepcopy(master), "requested_language": views.get("requested_language", "en"),
                               "presentations": deepcopy(views)}
    else:
        _settle_stale_or_expired(row, job, db)
    db.commit()
    return _public(db, row)


def _new_attestation(master, row) -> bool:
    """Whether `master` holds a doctor attestation the operation `row` has not already checked (B2)."""
    from app.features.plan_generation.application.plan_presentations import pending_attestation

    current = pending_attestation(master)
    if current is None:
        return False
    # A hold that is still on the master after this row finished was not resolved by it: a confirmed check
    # strips the hold on publish and a failed one withdraws it (F10), so a pending hold is the doctor's NEW
    # request - including the same words sent again after a failure (Fable audit 8 #3: that was a dead end).
    # Only a doctor action enqueues, so this never runs on its own.
    return row.status in TERMINAL


def read_presentation_refresh(db, *, job_id, clinic_id, doctor_id, expected_master_revision):
    job = _job(db, job_id, clinic_id, doctor_id, lock=True)
    row = (
        db.query(PlanPresentationRefresh)
        .filter_by(
            job_id=job_id,
            clinic_id=clinic_id,
            doctor_id=doctor_id,
            master_revision=expected_master_revision,
        )
        .with_for_update()
        .one_or_none()
    )
    if row is None:
        return None
    if _settle_stale_or_expired(row, job, db):
        db.commit()
    return _public(db, row)


def claim_presentation_refresh(db, *, operation_id, worker_id):
    metadata = (
        db.query(
            PlanPresentationRefresh.job_id,
            PlanPresentationRefresh.clinic_id,
            PlanPresentationRefresh.doctor_id,
        )
        .filter_by(id=operation_id)
        .one_or_none()
    )
    if metadata is None:
        return None
    job = _job(db, metadata.job_id, metadata.clinic_id, metadata.doctor_id, lock=True)
    row = db.query(PlanPresentationRefresh).filter_by(id=operation_id).with_for_update().one()
    if _settle_stale_or_expired(row, job, db):
        db.commit()
        return None
    if row.status in TERMINAL or (
        row.status == "running"
        and row.heartbeat_at
        and _utc(row.heartbeat_at) > _now() - timedelta(seconds=40)
    ):
        return None
    row.status = "running"
    row.worker_id = worker_id
    row.claim_token = uuid.uuid4().hex
    row.heartbeat_at = _now()
    row.attempt_count += 1
    db.commit()
    return {
        "refresh_id": row.id,
        "job_id": row.job_id,
        "clinic_id": row.clinic_id,
        "doctor_id": row.doctor_id,
        "master_revision": row.master_revision,
        "claim_token": row.claim_token,
        "attempt_no": row.attempt_count,
        "deadline_at": _utc(row.deadline_at),
        "snapshot": deepcopy(row.master_snapshot),
    }


def refresh_claim_is_current(db, ctx, *, exclusive=True):
    try:
        job = _job(db, ctx["job_id"], ctx["clinic_id"], ctx["doctor_id"], lock=exclusive)
    except JobNotFound:
        return False
    query = db.query(PlanPresentationRefresh).filter_by(id=ctx.get("refresh_id"), job_id=job.id)
    row = (query.with_for_update() if exclusive else query).one_or_none()
    if (
        row is None
        or row.status != "running"
        or row.claim_token != ctx.get("claim_token")
        or row.attempt_count != ctx.get("attempt_no")
    ):
        return False
    if _utc(row.deadline_at) <= _now() or not _current(job, db):
        return False
    try:
        _contract(job, row.master_revision)
    except (DomainError, ValueError, KeyError, TypeError):
        return False
    return True


def heartbeat_presentation_refresh(db, ctx):
    if not refresh_claim_is_current(db, ctx):
        db.rollback()
        return False
    db.query(PlanPresentationRefresh).filter_by(
        id=ctx["refresh_id"], claim_token=ctx["claim_token"]
    ).update({"heartbeat_at": _now()})
    db.commit()
    return True


def _publishable(master, current, views):
    """Raise unless publishing `views` keeps every invariant of the stored set.

    VERIFIED PROGRESS IS PUBLISHED; NOTHING ELSE IS (live preview 2026-10-07: a
    master gets exactly one refresh, uq_presentation_refresh_master, and the old
    all-four-or-nothing rule discarded a refresh that completed the requested
    language because another locale still failed, so that language could never
    be approved for the master). Every row claiming READY must materialize
    against this master (identity, coverage, numbers, script, English copy); a
    row that is not READY carries no text; no language READY in the stored set
    may be lost; and at least one language must become READY - a refresh that
    proved nothing new (unfunded, unresolved dispatch) is a failed refresh.
    Four-language completion is attested separately and stays incomplete until
    every locale is READY.
    """
    rows = views.get("presentations") or {}
    gained = False
    same_master = current.get("master_revision") == master.get("revision")
    before = (current.get("presentations") or {}) if same_master else {}
    for lang in LANGUAGES:
        row = rows.get(lang) or {}
        try:
            materialize_presentation(master, before.get(lang) or {}, expected_language=lang)
            was_ready = True
        except (ValueError, KeyError, TypeError, IndexError):
            was_ready = False
        if row.get("state") == "READY":
            materialize_presentation(master, row, expected_language=lang)
            gained = gained or not was_ready
            continue
        if row.get("text_by_path"):
            raise ValueError("an unavailable presentation carries text")
        if was_ready:
            raise ValueError("a ready presentation would be lost")
    if not gained:
        raise ValueError("no presentation became ready")


def finish_presentation_refresh(db, ctx, *, views=None, error_code=None, normalized=None):
    # Always acquire the parent then operation lock, matching admission/wire/approval ordering.
    job = _job(db, ctx["job_id"], ctx["clinic_id"], ctx["doctor_id"], lock=True)
    row = (
        db.query(PlanPresentationRefresh)
        .filter_by(id=ctx["refresh_id"], job_id=job.id)
        .with_for_update()
        .one_or_none()
    )
    if row is None or row.status != "running" or row.claim_token != ctx["claim_token"]:
        return False
    if _settle_stale_or_expired(row, job, db):
        db.commit()
        return False
    row.result_snapshot = deepcopy(views)
    ready = False
    published_master = None
    if views is not None and not error_code:
        try:
            master, current = _contract(job, row.master_revision)
            published_master = master
            if pending_localized_edit(master):
                # A doctor's localized edit is published only as its verified
                # English master, which must be exactly the pending master with
                # the pending sentences put into English (localized_edit.py).
                from app.features.plan_generation.application.localized_edit import is_normalization_of

                replacement = (normalized or {}).get("master")
                if not isinstance(replacement, dict) or not is_normalization_of(master, replacement):
                    raise ValueError("pending master not normalized")
                published_master, current = replacement, {}
            from app.features.plan_generation.application.plan_presentations import (
                ATTESTATION_KEY, pending_attestation,
            )

            if pending_attestation(published_master):
                # B2: the checked sentences are in the views; the attestation leaves the master (same revision).
                published_master = {key: value for key, value in published_master.items() if key != ATTESTATION_KEY}
            if views.get("master_revision") != published_master.get("revision"):
                raise ValueError("wrong master")
            _publishable(published_master, current, views)
            ready = True
        except (ValueError, KeyError, TypeError):
            error_code = "PRESENTATION_REFRESH_INCOMPLETE"
    if ready:
        result = deepcopy(job.result_json)
        if isinstance(views.get("attestation"), dict):
            # The doctor's attested sentences stay on record, with the check's answer for each (B2).
            result.setdefault("__meta", {}).setdefault("presentation_attestation_history", []).append(
                deepcopy(views["attestation"]))
            if published_master.get("revision") == master.get("revision"):
                master = published_master  # the same master, without the checked attestation
        if published_master is not master and not (isinstance(views.get("attestation"), dict)
                                                   and published_master.get("revision") == master.get("revision")):
            # The stored body is the English master from now on, and the
            # doctor's own words stay on record with their language.
            for key, value in published_master["plan"].items():
                result[key] = deepcopy(value)
            result.setdefault("__meta", {}).setdefault("localized_edit_history", []).append(
                deepcopy((normalized or {}).get("provenance") or {}))
            master = published_master
        result.setdefault("__meta", {})["clinical_master"] = deepcopy(master)
        result["__meta"]["plan_presentations"] = deepcopy(views)
        result["__meta"]["presentation_refresh_id"] = row.id
        from app.features.plan_generation.application.generation_completion import (
            record_generation_completion, completion_progress_step,
        )
        completion = record_generation_completion(result)
        job.progress_step = completion_progress_step(job.progress_step, job.status, completion)
        job.result_json = result
        row.status = "succeeded"
    else:
        row.status = "failed"
        row.error_code = error_code or "PRESENTATION_REFRESH_INCOMPLETE"
        # B2 (Fable audit 7 F10): a check that did not confirm every attested sentence ends the attestation; its
        # outcome (each sentence and the check's answer) is kept for the doctor to correct and check again.
        _withdraw_attestation(job, outcome=(views or {}).get("attestation") if isinstance(views, dict) else None,
                              code=row.error_code)
    row.completed_at = _now()
    db.commit()
    return ready


def _withdraw_attestation(job, *, outcome=None, code=None):
    from app.features.plan_generation.application.plan_presentations import ATTESTATION_KEY, pending_attestation

    result = deepcopy(job.result_json or {})
    meta = result.get("__meta") if isinstance(result.get("__meta"), dict) else None
    master = (meta or {}).get("clinical_master")
    held = pending_attestation(master)
    if held is None:
        return False
    master.pop(ATTESTATION_KEY, None)
    record = deepcopy(outcome) if isinstance(outcome, dict) else {
        "language": held["language"],
        "sentences": {path: {**sentence, "verified": False} for path, sentence in held["sentences"].items()}}
    record["outcome"] = "not_confirmed"
    if code:
        record["error_code"] = code
    meta.setdefault("presentation_attestation_history", []).append(record)
    job.result_json = result
    return True


def withdraw_attestation(db, *, job_id, clinic_id, doctor_id):
    """B2 (Fable audit 7 F11): an attestation whose check could not be enqueued leaves the master."""
    job = _job(db, job_id, clinic_id, doctor_id, lock=True)
    if _withdraw_attestation(job, code="ATTESTATION_NOT_ENQUEUED"):
        db.commit()
    else:
        db.rollback()


def queued_refreshes(db, limit=2):
    cutoff = _now() - timedelta(seconds=40)
    return (
        db.query(PlanPresentationRefresh.id, PlanPresentationRefresh.clinic_id)
        .filter(
            or_(
                PlanPresentationRefresh.status == "queued",
                (PlanPresentationRefresh.status == "running")
                & (PlanPresentationRefresh.heartbeat_at < cutoff),
            )
        )
        .order_by(PlanPresentationRefresh.created_at)
        .limit(limit)
        .all()
    )


async def reserve_refresh_call(
    ctx, call_index, stage, sha, request, *, reservation_token, artifact
):
    """Write-ahead capability for one presentation stage of this refresh only."""
    from app.core.db_thread import db_in_thread
    from app.core.db_retry import retry_db_outage
    from app.db.database import SessionLocal
    from app.features.plan_generation.application.dispatch_budget import (
        MAX_PRESENTATION_CALLS,
        PRESENTATION_STAGE_CAPS,
        PRESENTATION_STAGES,
        PhysicalCallCapReached,
        LogicalCallContractRefused,
    )
    from app.features.plan_generation.infrastructure.call_recorder import ClaimNotCurrentError

    def write():
        with SessionLocal() as db:
            if stage not in PRESENTATION_STAGES or not refresh_claim_is_current(db, ctx):
                raise ClaimNotCurrentError("Refresh claim, master or deadline is no longer current")
            existing = (
                db.query(PlanGenerationCall)
                .filter_by(reservation_token=reservation_token)
                .one_or_none()
            )
            if existing is not None:
                if (
                    existing.job_id,
                    existing.refresh_id,
                    existing.stage,
                    existing.prompt_sha,
                    existing.outcome,
                ) != (ctx["job_id"], ctx["refresh_id"], stage, sha, "pending"):
                    raise ClaimNotCurrentError("Refresh reservation identity mismatch")
                return existing.id
            rows = (
                db.query(PlanGenerationCall)
                .filter_by(job_id=ctx["job_id"], refresh_id=ctx["refresh_id"])
                .filter(PlanGenerationCall.outcome.notin_(NEVER_SENT_OUTCOMES))
                .all()
            )
            if len(rows) >= MAX_PRESENTATION_CALLS or sum(row.stage == stage for row in rows) >= PRESENTATION_STAGE_CAPS[stage]:
                raise PhysicalCallCapReached(
                    "The refresh presentation operations are fully reserved; no further request was sent"
                )
            if stage == "verify_plan_presentations" and not any(
                row.stage == "translate_plan_presentations" and row.outcome == "completed"
                for row in rows
            ):
                raise LogicalCallContractRefused(
                    "Refresh verification requires its own completed translation"
                )
            row = PlanGenerationCall(
                job_id=ctx["job_id"],
                refresh_id=ctx["refresh_id"],
                attempt_no=ctx["attempt_no"],
                call_index=call_index,
                stage=stage,
                prompt_sha=sha,
                reservation_token=reservation_token,
                outcome="pending",
                call_reason="Explicit refresh of the current English master presentation",
                logical_call=None,
                request_json=artifact,
                routing_tier=getattr(request, "routing_tier", None),
                reasoning_effort=getattr(request, "thinking_effort", None),
                deadline_s=int(request.deadline_s)
                if getattr(request, "deadline_s", None)
                else None,
                max_output_tokens=getattr(request, "max_output_tokens", None),
            )
            db.add(row)
            db.commit()
            ctx["presentation_counts"] = {
                name: sum(r.stage == name for r in rows) + int(stage == name)
                for name in PRESENTATION_STAGES
            }
            ctx["presentation_completed"] = [r.stage for r in rows if r.outcome == "completed"]
            return row.id

    return await retry_db_outage(
        lambda: db_in_thread(write), label="presentation_refresh_reservation"
    )


def refresh_usage(db, operation_id):
    from app.features.plan_generation.application.dispatch_budget import PRESENTATION_STAGES

    rows = (
        db.query(PlanGenerationCall.stage, PlanGenerationCall.outcome)
        .filter_by(refresh_id=operation_id)
        .filter(PlanGenerationCall.outcome.notin_(NEVER_SENT_OUTCOMES))
        .all()
    )
    return {
        "counts": {stage: sum(r.stage == stage for r in rows) for stage in PRESENTATION_STAGES},
        "completed": [r.stage for r in rows if r.outcome == "completed"],
    }


def replay_refresh_call(db, ctx, request):
    from app.features.plan_generation.application.call_ledger import prompt_sha
    from app.features.plan_generation.application.ports import LLMResponse
    from app.features.plan_generation.application.llm_functions import answer_schema_violations
    from app.features.plan_generation.infrastructure.call_recorder import ClaimNotCurrentError

    if not refresh_claim_is_current(db, ctx):
        raise ClaimNotCurrentError("Refresh master or claim changed before replay")
    sha = prompt_sha(request)
    stage_rows = (
        db.query(PlanGenerationCall)
        .filter_by(job_id=ctx["job_id"], refresh_id=ctx["refresh_id"], stage=request.generation_stage)
        .filter(PlanGenerationCall.outcome.notin_(NEVER_SENT_OUTCOMES))
        .all()
    )
    # An earlier attempt's reservation whose outcome is unknown may have reached
    # the vendor: nothing new is sent while it is unresolved. Pending rows of the
    # current attempt are this attempt's parallel chunk/locale requests in flight.
    if any(row.outcome == "pending" and row.attempt_no != ctx["attempt_no"] for row in stage_rows):
        raise DomainError(
            "An existing refresh dispatch has no reusable completed answer.",
            code="PRESENTATION_REFRESH_DISPATCH_UNRESOLVED",
        )
    # A replay answers only the identical request; another chunk's or locale's
    # completed row never replays for this one.
    rows = [row for row in stage_rows if row.prompt_sha == sha]
    if not rows:
        db.rollback()
        return None
    if len(rows) != 1 or rows[0].outcome != "completed":
        raise DomainError(
            "An existing refresh dispatch has no reusable completed answer.",
            code="PRESENTATION_REFRESH_DISPATCH_UNRESOLVED",
        )
    row = rows[0]
    if (
        row.prompt_sha != prompt_sha(request)
        or not isinstance(row.response_json, dict)
        or answer_schema_violations(request.generation_stage, row.response_json, request.tool_schema)
    ):
        raise DomainError(
            "The completed refresh response does not match the current request.",
            code="PRESENTATION_REFRESH_CONTRACT_CHANGED",
        )
    result = LLMResponse(
        tool_input=deepcopy(row.response_json),
        raw_text="",
        model=row.model or "",
        provider=row.provider,
        input_tokens=0,
        output_tokens=0,
        cache_read_tokens=0,
        cache_creation_tokens=0,
        latency_ms=0,
        estimated_cost_usd=0.0,
        replayed=True,
    )
    db.rollback()
    return result


def attest_presentation_texts(db, *, job_id, clinic_id, doctor_id, language, texts, expected_master_revision):
    """B2: hold the doctor's sentences for a refused language on the current draft's master (same revision).

    Only the current unapproved draft, only an UNVERIFIED language, only the paths it names, each for the
    exact English the master states (plan_presentations.attest_presentation). The check is a refresh
    operation enqueued by the caller; nothing is presented until that independent check confirms it."""
    from app.features.plan_generation.application.plan_presentations import attest_presentation

    job = _job(db, job_id, clinic_id, doctor_id, lock=True)
    if not _current(job, db):
        raise DomainError("Only the current unapproved draft can be corrected.", code="PRESENTATION_REFRESH_NOT_ALLOWED")
    _contract(job, expected_master_revision)
    try:
        job.result_json = attest_presentation(job.result_json or {}, language, texts, expected_master_revision)
    except ValueError as refused:
        code = str(refused)
        db.rollback()
        raise DomainError(f"The sentences cannot be attested ({code}).", code=code) from None
    db.commit()
