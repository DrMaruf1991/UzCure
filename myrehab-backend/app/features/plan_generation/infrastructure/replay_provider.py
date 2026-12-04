"""Replay a recorded generation without a provider (G0, spec §31).

`ScriptedLLMProvider` answers `call_with_tool` from a fixture of recorded
calls - the rows `RecordingLLMProvider` wrote for one real job, exported by
`scripts/export_generation_replay.py`. Lookup is by `(generation_stage,
prompt_sha)`: the same identity the recorder computed, so a replay only
succeeds when the pipeline sends the SAME prompt it sent live. That is the
point - a code change that alters a prompt fails the replay loudly, by stage
name, instead of silently returning a canned answer.

A missing key raises `ReplayMiss` naming the stage and the first 12 hex of
the hash; it never falls back to a default. Fixtures may also be keyed by
stage only (`prompt_sha == "*"`) for tests that deliberately exercise a
different prompt and only need a shaped answer.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.features.plan_generation.application.call_ledger import prompt_sha
from app.features.plan_generation.application.ports import LLMResponse


class ReplayMiss(RuntimeError):
    """The pipeline asked for a call the fixture does not hold."""


class ScriptedLLMProvider:
    def __init__(self, calls: list[dict[str, Any]]) -> None:
        self._by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for call in calls:
            key = (str(call.get("stage") or ""), str(call.get("prompt_sha") or "*"))
            self._by_key.setdefault(key, []).append(call)
        self.requests: list[Any] = []

    @classmethod
    def from_fixture(cls, path: str | Path) -> "ScriptedLLMProvider":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(list(data.get("calls") or []))

    async def call_with_tool(self, request: Any) -> LLMResponse:
        self.requests.append(request)
        stage = str(getattr(request, "generation_stage", None) or "unattributed")
        sha = prompt_sha(request)
        bucket = self._by_key.get((stage, sha)) or self._by_key.get((stage, "*"))
        if not bucket:
            raise ReplayMiss(
                f"no recorded call for stage={stage!r} prompt_sha={sha[:12]}; the pipeline "
                "sent a prompt the fixture never saw"
            )
        call = bucket.pop(0) if len(bucket) > 1 else bucket[0]
        outcome = str(call.get("outcome") or "completed")
        if outcome == "timeout":
            raise TimeoutError(
                f"replayed timeout at stage {stage} after {call.get('latency_ms', 0)} ms"
            )
        if outcome in {"truncated", "provider_error", "degenerate"}:
            from app.features.plan_generation.domain.errors import (
                DegenerateOutputError,
                ToolCallMissingError,
            )

            # A degenerate row's response_json is its partial diagnostic text,
            # never an answer, so it replays as the failure it recorded.
            error_type = DegenerateOutputError if outcome == "degenerate" else ToolCallMissingError
            err = error_type(
                f"replayed {outcome} at stage {stage}: {call.get('error_class') or ''}"
            )
            err.usage = {
                "input_tokens": call.get("input_tokens") or 0,
                "output_tokens": call.get("output_tokens") or 0,
                "cached_tokens": call.get("cached_tokens") or 0,
                "reasoning_tokens": call.get("reasoning_tokens") or 0,
                "estimated_cost_usd": call.get("estimated_cost_usd") or 0.0,
                "latency_ms": call.get("latency_ms") or 0,
                "model": call.get("model") or "",
                "provider": call.get("provider") or "replay",
            }
            raise err
        tool_input = call.get("response_json")
        if not isinstance(tool_input, dict):
            raise ReplayMiss(f"recorded call for stage={stage!r} has no structured response")
        return LLMResponse(
            tool_input=tool_input,
            raw_text=json.dumps(tool_input, ensure_ascii=False),
            input_tokens=int(call.get("input_tokens") or 0),
            output_tokens=int(call.get("output_tokens") or 0),
            cache_read_tokens=int(call.get("cached_tokens") or 0),
            cache_creation_tokens=0,
            latency_ms=int(call.get("latency_ms") or 0),
            model=str(call.get("model") or "replay"),
            estimated_cost_usd=float(call.get("estimated_cost_usd") or 0.0),
            truncated=False,
            stop_reason="completed",
            provider=str(call.get("provider") or "replay"),
            reasoning_tokens=int(call.get("reasoning_tokens") or 0),
        )

    async def preflight(self) -> dict:
        return {
            "ok": True,
            "transient": False,
            "model": "replay",
            "error_type": None,
            "message": "replay",
            "latency_ms": 0,
        }

    def get_status_map(self) -> dict:
        return {}
