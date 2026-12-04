"""G2b — the roots the two challenge agents proved the first pass had missed.

Each test pins one of them:
* H1 gap G2-a: a timeout in ANY stage is typed LLM_TIMEOUT, not
  LLM_UPSTREAM_ERROR ("try again"), because only plan authoring was typed;
* H2: `db_in_thread` carries the caller's context, so the call ledger's job id
  reaches `llm_usage_logs` (every row was written with job_id NULL);
* H2: a worker that loses the success fence persists nothing and notifies
  nobody, instead of firing the dedup-suppressing "awaiting approval" push.
"""
from __future__ import annotations

import asyncio
import contextvars
import re
from pathlib import Path

import pytest

from app.core.db_thread import db_in_thread
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.domain.errors import LLMTimeoutError
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider

REPO = Path(__file__).resolve().parents[2]


class _Timeout:
    """A provider whose call always exceeds its deadline."""

    async def call_with_tool(self, request):  # noqa: ANN001, D401
        raise TimeoutError("provider exceeded per-call deadline of 300s")


class _Req:
    def __init__(self, stage: str):
        self.generation_stage = stage
        self.system = [{"text": "s"}]
        self.user_message = "u"
        self.tool_schema = {"type": "object"}
        self.tool_name = "t"
        self.max_output_tokens = 4096
        self.thinking_effort = "medium"
        self.routing_tier = "balanced"
        self.deadline_s = 300


@pytest.mark.parametrize(
    "stage",
    ["clinical_interpretation", "claim_grounding", "claim_verification", "plan_generation"],
)
def test_a_timeout_in_any_stage_is_typed_llm_timeout(stage, monkeypatch):
    async def _run():
        call_ledger.begin("job-1", 1)
        prov = RecordingLLMProvider(_Timeout(), record_artifacts=False)
        monkeypatch.setattr(prov, "_insert_pending", lambda *a, **k: _none())
        monkeypatch.setattr(prov, "_finalise", lambda *a, **k: _none())
        with pytest.raises(LLMTimeoutError) as exc:
            await prov.call_with_tool(_Req(stage))
        assert exc.value.code == "LLM_TIMEOUT"
        assert exc.value.stage == stage
        assert exc.value.elapsed_s >= 0

    async def _none():
        return None

    asyncio.run(_run())


def test_the_typed_timeout_is_still_a_ledger_timeout_outcome():
    assert call_ledger._classify_exception(LLMTimeoutError("x", stage="claim_grounding")) == "timeout"


# ── H2: context across the executor ────────────────────────────────────────
_probe: contextvars.ContextVar[str | None] = contextvars.ContextVar("_probe", default=None)


def test_db_in_thread_carries_the_callers_context():
    async def _run():
        _probe.set("job-42")
        return await db_in_thread(lambda: _probe.get())

    assert asyncio.run(_run()) == "job-42", "run_in_executor does not copy context by itself"


def test_the_call_ledger_context_survives_the_thread_hop():
    async def _run():
        call_ledger.begin("job-77", 3)
        return await db_in_thread(lambda: call_ledger.current())

    ctx = asyncio.run(_run())
    assert ctx is not None and ctx["job_id"] == "job-77" and ctx["attempt_no"] == 3


# ── H2: the loser of the success fence is silent ───────────────────────────
def test_worker_returns_without_notifying_when_the_success_fence_is_lost():
    """The loser of the success fence is silent (audit H2).

    Was an xfail: the worker no longer sends the "plan awaiting approval" notice itself,
    so the old anchor (`plan_pending_approval` after mark_succeeded) no longer exists.
    Since E2-7 the completion notices are staged by job_repo.mark_succeeded inside the
    same transaction as the fenced UPDATE, and only when it matched a row; the worker
    returns on a lost fence before anything else runs.
    """
    src = (REPO / "app/features/plan_generation/jobs/worker.py").read_text(encoding="utf-8")
    after = src.split("_persisted = await job_repo.mark_succeeded", 1)[1]
    guard = after.split("logger.info", 1)[0]
    assert "if not _persisted:" in guard and "return" in guard
    code = "\n".join(line.split("#", 1)[0] for line in guard.splitlines()).lower()
    assert "notif" not in code and "push" not in code, code

    repo = (REPO / "app/features/plan_generation/infrastructure/job_repo.py").read_text(encoding="utf-8")
    body = repo.split("async def mark_succeeded", 1)[1].split("async def mark_failed", 1)[0]
    matched = body.index("if _n:")
    assert matched < body.index("queue_completion_notices("), (
        "completion notices are staged outside the branch where the fenced UPDATE matched"
    )
    assert body.count("queue_completion_notices(") == 1


def test_mark_succeeded_reports_the_fence_result():
    src = (REPO / "app/features/plan_generation/infrastructure/job_repo.py").read_text(encoding="utf-8")
    sig = re.search(r"async def mark_succeeded\([^)]*\)\s*->\s*(\w+):", src, re.S)
    assert sig and sig.group(1) == "bool"
    body = src.split("async def mark_succeeded", 1)[1].split("async def mark_failed", 1)[0]
    assert "return bool(_n)" in body and "plan_job_success_write_fenced_out" in body
