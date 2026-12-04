"""A generation that FAILS must still report what it cost.

THE DEFECT THIS PINS
--------------------
`_record_plan_usage` writes the canonical `llm_usage_logs` row from
`outcome.llm_*`. An outcome exists only on success — its own docstring says
"This closes that gap on the success path" — so a FAILED generation wrote no
usage row at all while the provider billed every token it generated.

Measured live 2026-07-27: a 6-run DeepSeek series produced 4 successes and 2
failures, and `llm_usage_logs` held exactly 4 deepseek rows for that window. One
unrecorded failure ran 456 s and issued several ceiling-sized calls.

This is the worst shape of a cost leak: spend RISES when generation goes wrong
(retries, truncation retries, forced-tool recoveries, the monolithic fallback)
and is reported as zero — so the 24h cost-alert job cannot fire on it, and the
cheapest-looking model may be the one wasting the most.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from app.features.plan_generation.application import spend_ledger


@dataclass
class _Resp:
    input_tokens: int = 1000
    output_tokens: int = 5000
    cache_read_tokens: int = 0
    reasoning_tokens: int = 0
    estimated_cost_usd: float = 0.012
    latency_ms: int = 4000
    model: str = "deepseek-chat"


def test_the_ledger_sums_every_call_not_only_the_last():
    """A failing generation's cost is the SUM of its calls — the retries are the
    whole point, and they are exactly what the old accounting dropped."""
    spend_ledger.begin()
    spend_ledger.record(_Resp())
    spend_ledger.record(_Resp(output_tokens=32000, estimated_cost_usd=0.04))
    spend_ledger.record(_Resp(output_tokens=32000, estimated_cost_usd=0.04))

    t = spend_ledger.totals()
    assert t["calls"] == 3
    assert t["output_tokens"] == 69000
    assert round(t["estimated_cost_usd"], 4) == 0.092
    assert t["model"] == "deepseek-chat"
    assert t["model_route"] == "deepseek-chat"


def test_an_empty_ledger_reports_zero_rather_than_raising():
    spend_ledger.begin()
    t = spend_ledger.totals()
    assert t == {
        "calls": 0,
        "aborted_calls": 0,
        "physical_calls": 0,
        "unknown_usage_calls": 0,
        "estimated_usage_calls": 0,  # OM-3: none of these is a reserved estimate
        "cost_is_partial": False,
        "call_entries": [],
        # RC-46: no calls means no stages, and an empty breakdown still
        # reconciles with the zero totals beside it.
        "by_stage": {},
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "reasoning_tokens": 0,
        "estimated_cost_usd": 0.0,
        "latency_ms": 0,
        "model": "",
        "model_route": "",
    }


def test_recording_without_an_open_ledger_is_a_no_op():
    """Call sites must be safe from tests, scripts, and the sync API path —
    accounting may never be the reason a generation fails."""
    spend_ledger._CALLS.set(None)
    spend_ledger.record(_Resp())  # must not raise
    assert spend_ledger.totals()["calls"] == 0


def test_ledgers_do_not_leak_between_concurrent_jobs():
    """Two plans generate at once on every real worker. Instance state would
    cross-contaminate — the shared-mutable-state trap this feature already
    shipped once. A ContextVar is copied per task, so each job sees only itself.
    """

    async def job(n_calls: int, out: int) -> dict:
        spend_ledger.begin()
        for _ in range(n_calls):
            await asyncio.sleep(0)  # force interleaving
            spend_ledger.record(_Resp(output_tokens=out))
        return spend_ledger.totals()

    async def go():
        return await asyncio.gather(job(2, 100), job(5, 7))

    a, b = asyncio.run(go())
    assert a["calls"] == 2 and a["output_tokens"] == 200
    assert b["calls"] == 5 and b["output_tokens"] == 35


def test_the_failure_recorder_preserves_each_completed_call_outcome(monkeypatch):
    """A failed generation does not rewrite earlier completed physical calls."""
    from app.features.plan_generation.jobs import worker

    written: list[dict] = []
    monkeypatch.setattr(worker, "log_llm_usage", lambda **kw: written.append(kw))

    spend_ledger.begin()
    spend_ledger.record(_Resp())
    spend_ledger.record(_Resp(output_tokens=32000))

    worker._record_failed_usage(
        db=object(), doctor_id=7, patient_id=42, clinic_id=1, totals=spend_ledger.totals()
    )

    assert len(written) == 2, "each physical provider response needs its own usage row"
    assert all(row["success"] is True and row["outcome"] == "completed" for row in written)
    assert all(row["provider"] == "deepseek" for row in written)
    assert [row["output_tokens"] for row in written] == [5000, 32000]
    assert all(row["user_id"] == 7 and row["patient_id"] == 42 for row in written)
    assert all(row["endpoint"] == "plan_v2" for row in written)


def test_multimodel_generation_persists_one_row_per_physical_call(monkeypatch):
    """A routing chain must not attribute Terra spend to the first Luna call.

    Reproduced live on 2026-08-28: job afdff570aee44cf2be76896f9247c5c4
    made one Luna call and one Terra call, but PostgreSQL row 1941 collapsed
    both into model=gpt-5.6-luna even though the Terra call alone cost $0.1618.
    `llm_usage_logs` promises one row per API call, so model-level governance
    requires two independently attributed rows.
    """
    from app.features.plan_generation.jobs import worker

    written: list[dict] = []
    monkeypatch.setattr(worker, "log_llm_usage", lambda **kw: written.append(kw))

    spend_ledger.begin()
    spend_ledger.record(_Resp(model="gpt-5.6-luna", output_tokens=439, estimated_cost_usd=0.00128))
    spend_ledger.record(
        _Resp(model="gpt-5.6-terra", output_tokens=12887, estimated_cost_usd=0.1618)
    )

    worker._record_failed_usage(
        db=object(), doctor_id=7, patient_id=42, clinic_id=1, totals=spend_ledger.totals()
    )

    assert len(written) == 2
    assert [row["model"] for row in written] == ["gpt-5.6-luna", "gpt-5.6-terra"]
    assert [row["output_tokens"] for row in written] == [439, 12887]
    assert [row["estimated_cost_usd"] for row in written] == [0.00128, 0.1618]


def test_a_failure_that_never_reached_the_provider_writes_nothing(monkeypatch):
    """A payload rejected before any LLM call cost nothing. A zero row would be
    noise in the cost table and would dilute the failure-spend signal."""
    from app.features.plan_generation.jobs import worker

    written: list[dict] = []
    monkeypatch.setattr(worker, "log_llm_usage", lambda **kw: written.append(kw))

    spend_ledger.begin()
    worker._record_failed_usage(
        db=object(), doctor_id=1, patient_id=1, clinic_id=1, totals=spend_ledger.totals()
    )

    assert written == []


def test_the_recorder_can_never_fail_the_job(monkeypatch):
    """Cost accounting is best-effort by contract. If it could raise, it would
    turn a recorded failure into an unrecorded crash — strictly worse."""
    from app.features.plan_generation.jobs import worker

    def boom(**_kw):
        raise RuntimeError("usage table unavailable")

    monkeypatch.setattr(worker, "log_llm_usage", boom)
    spend_ledger.begin()
    spend_ledger.record(_Resp())

    worker._record_failed_usage(
        db=object(), doctor_id=1, patient_id=1, clinic_id=1, totals=spend_ledger.totals()
    )  # must not raise


def test_the_worker_records_failure_spend_from_finally_not_per_branch():
    """Pins the STRUCTURE, not just the behaviour.

    `_run_job` has several failure branches (timeout, DomainError, cancelled,
    unexpected) and more will be added. If the recording call lived in each
    branch, the next branch added would silently reintroduce the hole. It must
    sit in `finally`, guarded by the success flag.
    """
    import inspect

    from app.features.plan_generation.jobs import worker

    src = inspect.getsource(worker._run_job_inner)
    assert "spend_ledger.begin()" in src
    assert "_record_failed_usage" in src
    finally_block = src.split("    finally:")[-1]
    assert "_record_failed_usage" in finally_block, (
        "failure spend must be recorded in `finally`, so a failure branch added "
        "later cannot reintroduce the unrecorded-spend hole"
    )
    assert "if _succeeded:" in finally_block, (
        "the single terminal persistence boundary must label success and failure "
        "without duplicating rows"
    )


def test_the_ledger_is_resolved_before_crossing_the_thread_boundary():
    """The trap that made the first deploy of this fix a no-op.

    `_record_failed_usage` runs via `db_in_thread`, i.e.
    `loop.run_in_executor(None, func)` — which does NOT propagate contextvars.
    Reading the task-scoped ledger from inside that thread saw an EMPTY one and
    returned before writing. Live on 2026-07-27 the deploy logged zero rows for
    three real failures, exactly as if the fix had never shipped.

    So the totals must be resolved in the async caller and passed in. Pinned on
    the signature AND the call site, because either one alone can regress.
    """
    import inspect

    from app.features.plan_generation.jobs import worker

    assert "totals" in inspect.signature(worker._record_failed_usage).parameters, (
        "totals must be passed in; reading the ContextVar inside the executor "
        "thread returns an empty ledger"
    )
    body = inspect.getsource(worker._record_failed_usage)
    assert "spend_ledger.totals()" not in body, (
        "must not resolve the ledger inside the thread — it is empty there"
    )
    caller = inspect.getsource(worker._run_job_inner).split("    finally:")[-1]
    assert "spend_ledger.totals()" in caller, (
        "the async caller must resolve the ledger before handing it to the thread"
    )


def test_contextvars_really_do_not_cross_run_in_executor():
    """Pins the PLATFORM behaviour the fix depends on, so the reasoning above is
    verified rather than asserted from memory."""
    import asyncio

    async def go():
        spend_ledger.begin()
        spend_ledger.record(_Resp())
        loop = asyncio.get_running_loop()
        in_thread = await loop.run_in_executor(None, lambda: spend_ledger.totals()["calls"])
        return spend_ledger.totals()["calls"], in_thread

    in_task, in_thread = asyncio.run(go())
    assert in_task == 1
    assert in_thread == 0, (
        "if this ever becomes 1, run_in_executor started propagating contextvars "
        "and the pass-in-totals workaround can be simplified"
    )
