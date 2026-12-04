"""Restart-safe worker for explicit presentation refresh operations only."""

from __future__ import annotations
import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import logging
import time
from types import SimpleNamespace
import uuid
from app.core.db_thread import db_in_thread
from app.db.rls_session import set_current_clinic, reset_current_clinic
from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.infrastructure import presentation_refresh as repo

logger = logging.getLogger(__name__)
_TASK = None
_ACTIVE = {}
_OWNER = "presentation-refresh-" + uuid.uuid4().hex


def start_presentation_refresh_worker():
    global _TASK
    if _TASK is None or _TASK.done():
        _TASK = asyncio.create_task(_loop())


async def stop_presentation_refresh_worker():
    tasks = [task for task in [_TASK, *_ACTIVE.values()] if task is not None]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def _transaction(fn):
    def invoke():
        from app.db.database import SessionLocal

        with SessionLocal() as db:
            return fn(db)

    return await db_in_thread(invoke)


async def _loop():
    from .worker import _claim_policy, _real_api_gate_allows_claims

    while True:
        try:
            rows = (
                await _transaction(lambda db: repo.queued_refreshes(db, max(0, 2 - len(_ACTIVE))))
                if len(_ACTIVE) < 2
                else []
            )
            for row in rows:
                if row.id in _ACTIVE:
                    continue
                policy = await db_in_thread(_claim_policy)
                if policy is None or not await db_in_thread(_real_api_gate_allows_claims):
                    # Reads settle the original deadline even during configuration holds.
                    def expire(db):
                        from app.models.plan_presentation_refresh import PlanPresentationRefresh

                        op = db.get(PlanPresentationRefresh, row.id)
                        if op is not None:
                            repo.read_presentation_refresh(
                                db,
                                job_id=op.job_id,
                                clinic_id=op.clinic_id,
                                doctor_id=op.doctor_id,
                                expected_master_revision=op.master_revision,
                            )

                    await _transaction(expire)
                    continue
                task = asyncio.create_task(
                    run_presentation_refresh(row.id, clinic_id=row.clinic_id, policy=policy)
                )
                _ACTIVE[row.id] = task
                task.add_done_callback(
                    lambda _task, operation_id=row.id: _ACTIVE.pop(operation_id, None)
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("presentation_refresh_poll_unavailable error=%s", type(exc).__name__)
        await asyncio.sleep(2)


from app.core.database_metrics import observe_database_operation


@observe_database_operation("presentation_refresh")
async def run_presentation_refresh(
    operation_id, *, clinic_id, policy, llm=None, known_identifiers=None
):
    from app.features.plan_generation.application.presentation_refresh import (
        refresh_master_presentations,
    )
    from app.features.plan_generation.infrastructure.configured_policy import generation_provider
    from app.features.plan_generation.infrastructure.llm_factory import build_llm_provider
    from .worker import _patient_known_identifiers
    from app.features.plan_generation.infrastructure.call_recorder import ClaimNotCurrentError

    clinic_token = set_current_clinic(clinic_id)
    ledger_token = call_ledger._CONTEXT.set(None)
    heartbeat = None
    ctx = None
    lost_claim = False
    this_task = asyncio.current_task()
    try:
        ctx = await _transaction(
            lambda db: repo.claim_presentation_refresh(
                db, operation_id=operation_id, worker_id=_OWNER
            )
        )
        if ctx is None:
            return False
        remaining = (ctx["deadline_at"] - datetime.now(timezone.utc)).total_seconds()
        deadline = time.monotonic() + max(0, remaining)
        usage = await _transaction(lambda db: repo.refresh_usage(db, operation_id))
        call_ledger.begin(
            ctx["job_id"], ctx["attempt_no"], physical_call_cap=5, presentation_usage=usage
        )
        call_ledger.current().update(
            {
                key: ctx[key]
                for key in (
                    "refresh_id",
                    "clinic_id",
                    "doctor_id",
                    "claim_token",
                    "master_revision",
                )
            }
        )
        spend_ledger.begin()

        async def beat():
            nonlocal lost_claim
            while True:
                await asyncio.sleep(8)
                if not await _transaction(lambda db: repo.heartbeat_presentation_refresh(db, ctx)):
                    lost_claim = True
                    this_task.cancel()
                    return

        heartbeat = asyncio.create_task(beat())
        async with asyncio.timeout(max(0, remaining)):
            provider = llm if llm is not None else await db_in_thread(build_llm_provider)
            if known_identifiers is None:

                def identities(db):
                    from app.models.plan_generation_job import PlanGenerationJob

                    patient_id = (
                        db.query(PlanGenerationJob.patient_id)
                        .filter_by(
                            id=ctx["job_id"], clinic_id=clinic_id, doctor_id=ctx["doctor_id"]
                        )
                        .scalar()
                    )
                    return (
                        _patient_known_identifiers(db, patient_id, clinic_id)
                        if patient_id is not None
                        else ()
                    )

                known_identifiers = await _transaction(identities)

            async def call(request):
                request = replace(
                    request,
                    job_deadline_monotonic=deadline,
                    generation_deadline_monotonic=deadline,
                    technical_attempt_limit=1,
                )
                replayed = await _transaction(lambda db: repo.replay_refresh_call(db, ctx, request))
                if replayed is not None:
                    return replayed
                return await provider.call_with_tool(request)

            def record(stage, index, response):
                return SimpleNamespace(
                    operation=stage, replayed=getattr(response, "replayed", False)
                )

            normalized = {}
            views = await refresh_master_presentations(
                master=ctx["snapshot"]["master"],
                requested_language=ctx["snapshot"]["requested_language"],
                call=call,
                record=record,
                deadline=deadline,
                policy=policy,
                # The vendor that receives the text (PLAN_LLM_PROVIDER), so the
                # privacy gate grades the dispatch that actually happens.
                provider=getattr(provider, "_configured_provider_name", None) or generation_provider(),
                known_identifiers=known_identifiers,
                previous_presentations=ctx["snapshot"].get("presentations"),
                normalized=normalized,
            )
            return await _transaction(
                lambda db: repo.finish_presentation_refresh(db, ctx, views=views, normalized=normalized)
            )
    except ClaimNotCurrentError:
        if ctx:
            await _transaction(
                lambda db: repo.finish_presentation_refresh(
                    db, ctx, error_code="STALE_MASTER_REVISION"
                )
            )
        return False
    except asyncio.CancelledError:
        if lost_claim and ctx:
            await _transaction(
                lambda db: repo.finish_presentation_refresh(
                    db, ctx, error_code="STALE_MASTER_REVISION"
                )
            )
        raise
    except Exception as exc:
        code = (
            "PRESENTATION_REFRESH_EXPIRED"
            if isinstance(exc, TimeoutError)
            else str(getattr(exc, "code", "PRESENTATION_REFRESH_FAILED"))
        )
        # Only fixed structural codes; never provider/error prose.
        if not code.replace("_", "").isalnum() or len(code) > 80:
            code = "PRESENTATION_REFRESH_FAILED"
        if ctx:
            try:
                await _transaction(
                    lambda db: repo.finish_presentation_refresh(db, ctx, error_code=code)
                )
            except Exception as failed:
                logger.warning(
                    "presentation_refresh_settlement_unavailable error=%s", type(failed).__name__
                )
        return False
    finally:
        if heartbeat:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
        if ctx:
            try:
                from app.features.plan_generation.infrastructure.usage_reconciliation import (
                    reconcile_canonical_job_usage,
                )

                await _transaction(
                    lambda db: reconcile_canonical_job_usage(db, job_id=ctx["job_id"])
                )
            except Exception as exc:
                logger.warning(
                    "presentation_refresh_usage_replay_unavailable error=%s", type(exc).__name__
                )
        call_ledger._CONTEXT.reset(ledger_token)
        reset_current_clinic(clinic_token)
