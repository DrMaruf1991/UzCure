"""Agent G — what actually bounds concurrent provider calls and total spend.

The question: with many concurrent generations, what is the ceiling on
(a) simultaneous provider calls and (b) money?

The answer these tests pin down: (a) is bounded, per PROCESS, with no tenant
term; (b) is not bounded at all. There is no budget, no spend cap, no
per-clinic quota and no kill switch anywhere in the feature. The only
money-shaped controls are a per-provider circuit breaker keyed on provider
name and a daily cost ALERT that observes after the fact.

NO network, NO provider, NO database.
"""

from __future__ import annotations

import pathlib

PKG = pathlib.Path(__file__).resolve().parents[2] / "app" / "features" / "plan_generation"
APP = PKG.parents[1]


def _src(rel: str) -> str:
    return (PKG / rel).read_text(encoding="utf-8")


# ── the concurrency ceiling ───────────────────────────────────────────────


def test_agentG_the_generation_ceiling_now_carries_a_per_tenant_share():
    """FIXED 2026-09-03. This test asserted the defect.

    `_max_inflight()` still reads one global integer and the dispatcher still
    compares it against a module-level set of tasks, and that comparison still
    mentions no tenant -- correctly, because it is the PROCESS ceiling. What did
    not exist was a second comparison beside it. One clinic could hold all six
    slots, and with the widest in-job fan-out all 48 of the process's
    simultaneous provider calls, while every other clinic waited.

    `_max_inflight_per_clinic()` is that second bound: configuration
    (`PLAN_GENERATION_MAX_INFLIGHT_PER_CLINIC`), read per call, clamped to the
    process ceiling, and compared against a per-clinic count of the tasks this
    process owns. Behaviour is asserted in
    tests/unit/test_worker_reliability_fixes.py; this pins the shape.
    """
    from app.core.config import get_settings
    from app.features.plan_generation.jobs import worker

    src = _src("jobs/worker.py")
    # Sliced at the blank-line boundary between top-level definitions, not at a
    # byte count: the per-tenant ceiling and the measurement it is derived from
    # now sit directly below this one, and a fixed window swept them in.
    process_ceiling = src.split("def _max_inflight(", 1)[1].split("\n\n\n", 1)[0]
    assert "PLAN_GENERATION_MAX_INFLIGHT" in process_ceiling
    for tenant_term in ("clinic", "doctor", "patient", "tenant"):
        assert tenant_term not in process_ceiling.lower(), (
            f"{tenant_term} appeared in the PROCESS ceiling; it belongs in the "
            "per-tenant one beside it"
        )

    # Draft-only claims (QueuedJob.draft_only) make no paid call and hold no slot.
    assert "if len(_INFLIGHT_TASKS) - len(_DRAFT_ONLY_IDS) >= _max_inflight() and not draft_only:" in src
    # The share is work-conserving: it defers a clinic while another one waits
    # (behaviour: test_generation_fan_out_is_bounded, test_a_clinic_share_never_idles_a_free_slot).
    share = src.split("def _clinic_share_defers(", 1)[1].split(chr(10) * 3, 1)[0]
    assert "share = _max_inflight_per_clinic()" in share and "_INFLIGHT_BY_CLINIC.get(clinic_id, 0) < share" in share, (
        "the per-tenant bound is gone; one clinic can hold the whole process again")
    assert isinstance(get_settings().PLAN_GENERATION_MAX_INFLIGHT, int)
    assert worker._max_inflight_per_clinic() <= worker._max_inflight()


def test_agentG_the_dispatch_queue_is_now_round_robin_across_clinics():
    """FIXED 2026-09-03. This test asserted the defect.

    `_queued_jobs` was `ORDER BY created_at, id LIMIT 20` -- global FIFO, so a
    clinic with twenty queued cases WAS the dispatch window and the per-tenant
    quota alone could not help: the deferred rows were the only rows.

    It now ranks each clinic's queue independently and orders by that rank, so
    every clinic's oldest job is dispatched before any clinic's second.
    """
    src = _src("jobs/worker.py")
    body = src.split("def _queued_jobs", 1)[1].split("\n\n\n", 1)[0]
    assert 'PlanGenerationJob.status == "queued"' in body
    assert "partition_by=PlanGenerationJob.clinic_id" in body, (
        "the fairness term is gone; re-audit starvation"
    )
    assert "row_number()" in body


# The former negative census asserted that monetary controls did not exist.
# That finding is superseded by test_generation_wire_spend_budget: real adapter
# dispatch refusal, unknown-usage retention, recovery and durable cap tests.


def test_agentG_the_spend_ledger_only_records_it_never_refuses():
    """`SpendTrackingLLMProvider.call_with_tool` awaits the inner call FIRST and
    records afterwards. It has no pre-call check of any kind."""
    from app.features.plan_generation.application.spend_ledger import (
        SpendTrackingLLMProvider,
    )
    import inspect as _inspect

    body = _inspect.getsource(SpendTrackingLLMProvider.call_with_tool)
    assert "response = await self._inner.call_with_tool(request)" in body
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    call_at = next(i for i, ln in enumerate(lines) if "await self._inner" in ln)
    record_at = next(i for i, ln in enumerate(lines) if ln.startswith("record("))
    assert record_at > call_at, "recording happens after the money is spent"
    assert "raise" not in body, "the ledger acquired the power to refuse; re-audit"


def test_agentG_the_generation_endpoint_is_deliberately_not_rate_limited():
    """routes.py:280-286 states it in a comment; this pins the behaviour."""
    src = _src("api/routes.py")
    head = src.split("async def enqueue_plan_job", 1)[0][-900:]
    assert "Deliberately NOT rate limited" in head
    assert "@limiter.limit" not in head.split("Deliberately NOT rate limited")[-1]


def test_agentG_the_only_money_shaped_control_is_a_retry_budget_in_seconds():
    """`RateLimitRetryLLMProvider` bounds WAITING, not spending. Under the
    three-call contract (owner, 2026-10-09) it buys no retry at all (each retry
    was another billable call): zero attempts, not configurable; the seconds
    budget and backoff table remain only as the bound of a wait that never runs."""
    from app.features.plan_generation.infrastructure import rate_limit_retry_provider as r

    assert r._MAX_ATTEMPTS == 0
    assert r._TOTAL_BUDGET_S == 180.0
    assert r._BACKOFF_SECONDS == (20.0, 45.0, 90.0)
    src = _src("infrastructure/rate_limit_retry_provider.py")
    assert "usd" not in src.lower(), "the retry budget became cost-aware; re-audit"


# ── idempotency: can one clinical question be billed twice? ───────────────


def test_agentG_the_request_hash_excludes_transport_metadata():
    """A prior adversarial review closed this: `__trace_context` carries a fresh
    traceparent per HTTP request and used to be inside the identity hash.
    Pinned so a reordering cannot reintroduce it."""
    from app.features.plan_generation.api.routes import _hash_payload

    base = {"doctor_id": 1, "clinic_id": 2, "patient_id": 3, "case_history_text": "x"}
    a = _hash_payload({**base, "__trace_context": {"traceparent": "00-aaa-111-01"}})
    b = _hash_payload({**base, "__trace_context": {"traceparent": "00-bbb-222-01"}})
    assert a == b, "two retries of one submission hash differently -> two bills"
    assert _hash_payload(base) == a


def test_agentG_ATTACK_one_changed_character_defeats_idempotency_entirely():
    """The identity is a hash of the exact case text. A doctor who edits a
    trailing space between two submits gets two full paid generations, and both
    guards (the DB index and the in-flight lookup) miss."""
    from app.features.plan_generation.api.routes import _hash_payload

    base = {"doctor_id": 1, "clinic_id": 2, "patient_id": 3, "case_history_text": "knee pain"}
    assert _hash_payload(base) != _hash_payload({**base, "case_history_text": "knee pain "})


def test_agentG_ATTACK_the_idempotency_scope_is_the_doctor_not_the_patient():
    """Both guards filter on doctor_id, so two clinicians in one clinic asking
    the same question about the same patient are two paid generations
    (routes.py:406-408, models/plan_generation_job.py:31-39)."""
    src = _src("api/routes.py")
    guard = src.split("submission = await enqueue_submission", 1)[1][:220]
    assert "doctor_id=current_user.id" in guard

    from app.models.plan_generation_job import PlanGenerationJob

    index = next(
        ix for ix in PlanGenerationJob.__table__.indexes if ix.name == "uq_plan_job_inflight_hash"
    )
    assert [c.name for c in index.columns] == ["doctor_id", "clinic_id", "request_hash"]
    assert index.unique is True
