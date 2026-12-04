"""Usage a finished job lost to a long outage is rebuilt from the call ledger (ledger OM-14).

The worker writes its canonical usage rows once, in the terminal `finally`,
after the terminal write already spent its outage retry. An outage longer than
that left a job whose provider spend appeared in no usage row, so the cost
alert could not see it. The call ledger survives (reserved before the request,
finalised through its own outage retry); the sweep now replays it.

Driven through the real worker and the real sweep over SQLite, with the
worker's terminal usage writes failing as they do while the database is down.
"""

from __future__ import annotations

from sqlalchemy.exc import OperationalError

from app.features.plan_generation.jobs import worker
from app.models.llm_usage_log import LLMUsageLog
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    RecordedLeaf,
    call_rows,
    good_outcome,
    job_row,
    patch_pipeline,
    real_db,
    request,
    seed_job,
)


def _down(*args, **kwargs):
    raise OperationalError("INSERT", {}, Exception("server closed the connection unexpectedly"))


def _usage(factory, job_id):
    with factory() as s:
        return [
            (row.physical_call_id, row.output_tokens)
            for row in s.query(LLMUsageLog).filter(LLMUsageLog.job_id == job_id)
        ]


async def test_the_sweep_rebuilds_usage_rows_the_terminal_path_lost(real_db, monkeypatch):
    from app.services import generation_notifications

    seed_job(real_db.factory, "lost-usage")
    leaf = RecordedLeaf()

    async def script(llm, report):
        await report("author_grounded_rehabilitation_plan")
        await llm.call_with_tool(request())
        return good_outcome()

    patch_pipeline(monkeypatch, leaf, script)
    # The outage outlasts the terminal path: every usage write it makes fails.
    monkeypatch.setattr(worker, "_record_generation_usage", _down)
    monkeypatch.setattr(worker, "_canonical_usage_if_claim_current", _down)
    await worker._run_job(job_id="lost-usage", payload=dict(PAYLOAD))

    calls = call_rows(real_db.factory, "lost-usage")
    assert [c.outcome for c in calls] == ["completed"]
    assert job_row(real_db.factory, "lost-usage").status == "succeeded"
    assert _usage(real_db.factory, "lost-usage") == [], "the outage did not lose the rows"

    monkeypatch.setattr(
        generation_notifications,
        "reconcile_completion_notices",
        lambda bind: {"recovered": 0, "deferred": 0},
    )
    swept = worker._sweep_stuck_jobs()
    assert _usage(real_db.factory, "lost-usage") == [(calls[0].id, 50)], (
        "paid spend stayed invisible to every usage row after the database returned"
    )
    assert swept["usage_replayed"] == ["lost-usage"]

    # Idempotent: a second sweep selects nothing and writes nothing twice.
    assert worker._sweep_stuck_jobs()["usage_replayed"] == []
    assert len(_usage(real_db.factory, "lost-usage")) == 1
