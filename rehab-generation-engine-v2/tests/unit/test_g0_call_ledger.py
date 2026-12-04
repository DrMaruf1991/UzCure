"""G0 — every physical model call is written BEFORE it is issued and finalised
with what the provider reported, including the calls that raise.

Reproduces audit C-C6: 14 of 41 production failures died on a timed-out or
truncated call that was billed and recorded nowhere. On the pre-G0 tree the
`plan_generation_calls` table and `spend_ledger.record_aborted` do not exist,
so every test here fails there; after G0 they pass.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.domain.errors import ToolCallMissingError
from tests._reference_rows import ledgers_open_for_claimed_jobs
from tests.fixture_schema import create_tables


@dataclass(frozen=True)
class _Req:
    system: list
    user_message: str
    tool_schema: dict
    tool_name: str
    max_output_tokens: int = 2048
    thinking_effort: str | None = "low"
    routing_tier: str | None = "balanced"
    deadline_s: float | None = 120.0
    # The first of the three generation calls. `clinical_interpretation` is a
    # retired stage the three-call contract refuses before dispatch (2026-10-09).
    generation_stage: str | None = "assess_patient_context"
    complexity_class: str | None = "moderate"


class _Resp:
    tool_input = {"ok": True}
    input_tokens = 1000
    output_tokens = 200
    cache_read_tokens = 300
    reasoning_tokens = 50
    latency_ms = 1234
    estimated_cost_usd = 0.0123
    model = "gpt-5.6-terra"
    provider = "openai"


class _Provider:
    def __init__(self, behaviour: str) -> None:
        self.behaviour = behaviour
        self.calls = 0

    async def call_with_tool(self, request: Any) -> Any:
        self.calls += 1
        if self.behaviour == "ok":
            return _Resp()
        if self.behaviour == "timeout":
            raise TimeoutError("deadline")
        if self.behaviour == "truncated":
            # The adapter's truncation carries LLM_TRUNCATED (openai_provider.py).
            err = ToolCallMissingError("ceiling", code="LLM_TRUNCATED")
            err.usage = {
                "input_tokens": 900,
                "output_tokens": 32768,
                "cached_tokens": 0,
                "reasoning_tokens": 30000,
                "estimated_cost_usd": 0.66,
                "latency_ms": 300000,
                "model": "gpt-5.6-terra",
                "provider": "openai",
            }
            raise err
        raise RuntimeError("boom")


@pytest.fixture(autouse=True)
def _schema(monkeypatch):
    from app.db.database import engine
    from app.features.plan_generation.infrastructure import job_repo
    from app.models.plan_generation_call import PlanGenerationCall

    create_tables(engine, [PlanGenerationCall.__table__])
    # These tests are about recording, so the claim owns its job; the lease
    # fence itself is tested in test_a_displaced_claim_writes_nothing.py.
    monkeypatch.setattr(job_repo, "claim_is_current", lambda db, **kw: True)
    with ledgers_open_for_claimed_jobs(monkeypatch):
        yield
    # The tests open the ledger outside a task; do not leak it into later tests.
    call_ledger._CONTEXT.set(None)


def _rows(job_id: str) -> list[dict[str, Any]]:
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall

    db = SessionLocal()
    try:
        return [
            {
                "stage": r.stage,
                "outcome": r.outcome,
                "call_index": r.call_index,
                "attempt_no": r.attempt_no,
                "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens,
                "cost": float(r.estimated_cost_usd or 0),
                "error_class": r.error_class,
                "prompt_sha": r.prompt_sha,
                "request_json": r.request_json,
                "response_json": r.response_json,
                "model": r.model,
            }
            for r in db.query(PlanGenerationCall)
            .filter(PlanGenerationCall.job_id == job_id)
            .order_by(PlanGenerationCall.call_index)
            .all()
        ]
    finally:
        db.close()


def _req() -> _Req:
    return _Req(system=[{"type": "text", "text": "SYS"}], user_message="CASE", tool_schema={"type": "object"}, tool_name="t")


def test_completed_call_is_written_ahead_and_finalised_with_usage():
    job_id = "g0-ok-0000000000000000000000000001"
    provider = RecordingLLMProvider(_Provider("ok"))
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    resp = asyncio.run(provider.call_with_tool(_req()))
    assert resp.tool_input == {"ok": True}
    rows = _rows(job_id)
    assert [r["outcome"] for r in rows] == ["completed"]
    row = rows[0]
    assert row["stage"] == "assess_patient_context" and row["attempt_no"] == 1
    assert row["input_tokens"] == 1000 and row["output_tokens"] == 200 and row["cost"] == pytest.approx(0.0123)
    assert row["request_json"]["user_message"] == "CASE" and row["response_json"] == {"ok": True}
    assert row["prompt_sha"] == call_ledger.prompt_sha(_req())


def test_a_truncated_call_books_its_billed_usage():
    job_id = "g0-trunc-00000000000000000000000001"
    provider = RecordingLLMProvider(_Provider("truncated"))
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    with pytest.raises(ToolCallMissingError):
        asyncio.run(provider.call_with_tool(_req()))
    rows = _rows(job_id)
    assert [r["outcome"] for r in rows] == ["truncated"]
    assert rows[0]["output_tokens"] == 32768 and rows[0]["cost"] == pytest.approx(0.66)
    assert rows[0]["error_class"] == "ToolCallMissingError"
    totals = spend_ledger.totals()
    assert totals["calls"] == 0 and totals["aborted_calls"] == 1
    assert totals["estimated_cost_usd"] == pytest.approx(0.66)
    assert totals["by_stage"]["assess_patient_context"]["aborted_calls"] == 1


def test_postprocessing_fault_retains_encrypted_response_without_completed_outcome():
    from app.features.plan_generation.domain.errors import LLMPostprocessingError

    class LocalFault:
        async def call_with_tool(self, request):
            error = LLMPostprocessingError("Local processing failed")
            error.usage = {"input_tokens": 100, "output_tokens": 20, "cached_tokens": 10,
                           "estimated_cost_usd": .002, "model": "gpt-5.6-terra"}
            error.response_artifact = {"facts": [{"source_quote": "Exact recorded provider content"}]}
            raise error

    job_id = "g0-local-000000000000000000000001"
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    with pytest.raises(LLMPostprocessingError):
        asyncio.run(RecordingLLMProvider(LocalFault()).call_with_tool(_req()))
    rows = _rows(job_id)
    assert len(rows) == 1
    assert rows[0]["outcome"] == "provider_error"
    assert rows[0]["error_class"] == "LLMPostprocessingError"
    assert rows[0]["input_tokens"] == 100 and rows[0]["output_tokens"] == 20
    assert rows[0]["response_json"] == {"facts": [{"source_quote": "Exact recorded provider content"}]}
    assert spend_ledger.totals()["aborted_calls"] == 1


def test_a_timeout_is_recorded_with_no_tokens_and_elapsed_latency():
    job_id = "g0-tmo-000000000000000000000000001"
    provider = RecordingLLMProvider(_Provider("timeout"))
    spend_ledger.begin()
    call_ledger.begin(job_id, 2)
    with pytest.raises(TimeoutError):
        asyncio.run(provider.call_with_tool(_req()))
    rows = _rows(job_id)
    assert rows[0]["outcome"] == "timeout" and rows[0]["attempt_no"] == 2
    assert rows[0]["input_tokens"] is None
    assert spend_ledger.totals()["aborted_calls"] == 1


def test_call_indexes_are_sequential_within_a_job():
    job_id = "g0-seq-000000000000000000000000001"
    provider = RecordingLLMProvider(_Provider("ok"))
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    from dataclasses import replace

    from app.features.plan_generation.application.dispatch_budget import GENERATION_STAGES

    for stage in GENERATION_STAGES:  # the three calls; a second of one stage is refused
        asyncio.run(provider.call_with_tool(replace(_req(), generation_stage=stage)))
    assert [r["call_index"] for r in _rows(job_id)] == [0, 1, 2]


def test_no_context_means_no_dispatch_and_no_rows():
    """No ledger, no dispatch (audit A7). This test used to assert the opposite:
    with no context the call passed through unrecorded, which is how host
    evaluation scripts made 384 calls ($65.45) that no table held and no cap
    met. The request is refused before the provider sees it; nothing is written."""
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall

    inner = _Provider("ok")
    provider = RecordingLLMProvider(inner)
    with SessionLocal() as db:
        before = db.query(PlanGenerationCall).count()
    token = call_ledger._CONTEXT.set(None)
    try:
        with pytest.raises(call_ledger.UnledgeredDispatchError):
            asyncio.run(provider.call_with_tool(_req()))
    finally:
        call_ledger._CONTEXT.reset(token)
    assert inner.calls == 0
    with SessionLocal() as db:
        assert db.query(PlanGenerationCall).count() == before


def test_replay_provider_answers_only_the_recorded_prompt():
    from app.features.plan_generation.infrastructure.replay_provider import (
        ReplayMiss,
        ScriptedLLMProvider,
    )

    req = _req()
    fixture = {
        "calls": [
            {
                "stage": "assess_patient_context",
                "prompt_sha": call_ledger.prompt_sha(req),
                "outcome": "completed",
                "response_json": {"ok": True},
                "input_tokens": 10,
                "output_tokens": 5,
                "model": "gpt-5.6-terra",
            }
        ]
    }
    scripted = ScriptedLLMProvider(fixture["calls"])
    assert asyncio.run(scripted.call_with_tool(req)).tool_input == {"ok": True}
    other = _Req(system=[{"type": "text", "text": "SYS"}], user_message="DIFFERENT", tool_schema={"type": "object"}, tool_name="t")
    with pytest.raises(ReplayMiss) as excinfo:
        asyncio.run(scripted.call_with_tool(other))
    assert "assess_patient_context" in str(excinfo.value)


def test_export_fixture_round_trips_through_the_replay_provider(tmp_path):
    job_id = "g0-export-0000000000000000000000001"
    provider = RecordingLLMProvider(_Provider("ok"))
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    asyncio.run(provider.call_with_tool(_req()))
    import importlib.util
    import pathlib

    spec = importlib.util.spec_from_file_location(
        "export_generation_replay", pathlib.Path(__file__).resolve().parents[2] / "scripts/export_generation_replay.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)

    out = tmp_path / "fixture.json"
    assert module.main(["x", job_id, str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["job_id"] == job_id and len(data["calls"]) == 1
    from app.features.plan_generation.infrastructure.replay_provider import ScriptedLLMProvider

    scripted = ScriptedLLMProvider.from_fixture(out)
    assert asyncio.run(scripted.call_with_tool(_req())).tool_input == {"ok": True}
