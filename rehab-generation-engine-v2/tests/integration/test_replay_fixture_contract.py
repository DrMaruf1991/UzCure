"""The replay loop: a recorded generation is re-runnable without paying again.

This is the debugging contract the owner set on 2026-09-03:

    ONE REAL CAPTURE -> DETERMINISTIC REPLAY FIXTURES -> FIND ALL SHARED ROOTS
    -> FIX IN COHERENT BATCHES -> UNIT/CONTRACT/INTEGRATION -> ONE LIVE RUN

never FIX -> PAID GENERATION -> NEXT ERROR -> FIX -> PAID GENERATION.

Nine staging generations are captured in the protected artifact store (their
request and response artifacts are PHI-shaped and never enter this repository).
This test does not need them: it pins the CONTRACT that makes replay possible,
using a fixture built here. If any part of that contract breaks, the replay loop
silently stops being usable and the debugging loop quietly becomes paid again —
which is the failure this file exists to prevent.

The exported fixtures live in the scratchpad as `replay/<job8>.json` and carry,
per call: stage, prompt_sha, outcome, model, tier, effort, deadline, ceiling,
the token counts, the cost, the error class, and the full request and response.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application.call_ledger import prompt_sha
from app.features.plan_generation.infrastructure.replay_provider import (
    ReplayMiss,
    ScriptedLLMProvider,
)


class _Req:
    def __init__(self, stage: str, user_message: str = "u"):
        self.generation_stage = stage
        self.system = [{"type": "text", "text": "s"}]
        self.user_message = user_message
        self.tool_schema = {"type": "object", "properties": {}}
        self.tool_name = "t"
        self.max_output_tokens = 4096
        self.thinking_effort = "medium"
        self.routing_tier = "balanced"
        self.deadline_s = 300


def _fixture(tmp_path: Path, calls: list[dict]) -> Path:
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps({"job_id": "test", "calls": calls}, ensure_ascii=False), encoding="utf-8")
    return path


def _recorded(stage: str, request, *, outcome: str = "completed", tool_input=None, **extra) -> dict:
    return {
        "attempt_no": 1,
        "call_index": 0,
        "stage": stage,
        "prompt_sha": prompt_sha(request),
        "outcome": outcome,
        "provider": "openai",
        "model": "gpt-5.6-terra",
        "routing_tier": "balanced",
        "reasoning_effort": "medium",
        "deadline_s": 300,
        "max_output_tokens": 4096,
        "input_tokens": 1000,
        "cached_tokens": 800,
        "output_tokens": 200,
        "reasoning_tokens": 100,
        "latency_ms": 1234,
        "estimated_cost_usd": 0.01,
        "error_class": None,
        "request_json": {"user_message": request.user_message},
        # The recorder stores the tool input itself as the response artifact,
        # which is exactly what the replayer hands back. Verified against a real
        # exported fixture: its first call carries the complexity-profile fields
        # at the top level, not wrapped.
        "response_json": tool_input if tool_input is not None else {"ok": True},
        **extra,
    }


def test_an_identical_request_replays_its_recorded_answer(tmp_path):
    req = _Req("claim_grounding")
    provider = ScriptedLLMProvider.from_fixture(_fixture(tmp_path, [_recorded("claim_grounding", req)]))
    resp = asyncio.run(provider.call_with_tool(req))
    assert resp.tool_input == {"ok": True}
    assert resp.input_tokens == 1000 and resp.output_tokens == 200
    assert resp.cache_read_tokens == 800


def test_a_changed_prompt_is_a_miss_not_a_wrong_answer(tmp_path):
    """The whole point: if a fix changes what the pipeline SENDS, replay must
    say so loudly instead of handing back an answer to a different question."""
    recorded = _Req("claim_grounding", "the original prompt")
    provider = ScriptedLLMProvider.from_fixture(_fixture(tmp_path, [_recorded("claim_grounding", recorded)]))
    with pytest.raises(ReplayMiss) as exc:
        asyncio.run(provider.call_with_tool(_Req("claim_grounding", "a prompt the fixture never saw")))
    assert "never saw" in str(exc.value)


def test_a_recorded_timeout_replays_as_a_timeout(tmp_path):
    req = _Req("claim_verification")
    provider = ScriptedLLMProvider.from_fixture(
        _fixture(tmp_path, [_recorded("claim_verification", req, outcome="timeout")])
    )
    with pytest.raises(TimeoutError):
        asyncio.run(provider.call_with_tool(req))


def test_a_recorded_truncation_replays_with_its_billed_usage(tmp_path):
    from app.features.plan_generation.domain.errors import ToolCallMissingError

    req = _Req("registry_targeting")
    provider = ScriptedLLMProvider.from_fixture(
        _fixture(tmp_path, [_recorded("registry_targeting", req, outcome="truncated", output_tokens=5121)])
    )
    with pytest.raises(ToolCallMissingError) as exc:
        asyncio.run(provider.call_with_tool(req))
    assert exc.value.usage["output_tokens"] == 5121, "a replayed failure carries what it cost"


def test_repeated_batches_replay_in_recorded_order(tmp_path):
    """Verification sends many prompts to one stage; each must get its own answer."""
    reqs = [_Req("claim_verification", f"batch {i}") for i in range(3)]
    calls = [
        _recorded("claim_verification", r, tool_input={"verdicts": [{"i": i}]})
        for i, r in enumerate(reqs)
    ]
    provider = ScriptedLLMProvider.from_fixture(_fixture(tmp_path, calls))
    got = [asyncio.run(provider.call_with_tool(r)).tool_input for r in reqs]
    assert got == [{"verdicts": [{"i": 0}]}, {"verdicts": [{"i": 1}]}, {"verdicts": [{"i": 2}]}]


def test_the_exporter_records_everything_replay_needs():
    """The exporter and the replayer must not drift apart."""
    src = (Path(__file__).resolve().parents[2] / "scripts/export_generation_replay.py").read_text(
        encoding="utf-8"
    )
    for field in (
        "stage", "prompt_sha", "outcome", "model", "routing_tier", "reasoning_effort",
        "deadline_s", "max_output_tokens", "input_tokens", "cached_tokens", "output_tokens",
        "reasoning_tokens", "latency_ms", "estimated_cost_usd", "error_class",
        "request_json", "response_json",
    ):
        assert f'"{field}"' in src, f"the exporter drops {field}, which replay needs"
