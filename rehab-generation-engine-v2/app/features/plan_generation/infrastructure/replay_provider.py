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

EVERY RECORDED CALL ANSWERS ONCE (A08-3). The last call of a stage used to be
served forever, so a pipeline that made one call more than the recording held
was answered, and an offline call-count proof could not fail. A call beyond the
recording raises `ReplayExhausted`. A recorded failure replays as its own
class: a `provider_error` as an exception named after the recorded SDK class
(so the provider classifier reads it exactly as it read the live one), a
`truncated` call with its `LLM_TRUNCATED` code.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.features.plan_generation.application.call_ledger import prompt_sha
from app.features.plan_generation.application.ports import LLMResponse


class ReplayMiss(RuntimeError):
    """The pipeline asked for a call the fixture does not hold."""


class ReplayExhausted(ReplayMiss):
    """The pipeline asked for more calls of a stage than were recorded."""


class ReplayedProviderError(RuntimeError):
    """Base of a replayed provider failure; subclassed per recorded SDK class."""


_REPLAYED_CLASSES: dict[str, type[ReplayedProviderError]] = {}


def _replayed_class(name: str) -> type[ReplayedProviderError]:
    """A class carrying the recorded SDK class NAME, which is what the provider
    classifier keys on (`_TRANSIENT_CLASS_NAMES`, NotFoundError, ...)."""
    safe = name if name.isidentifier() else "ReplayedProviderError"
    if safe == "ReplayedProviderError":
        return ReplayedProviderError
    cls = _REPLAYED_CLASSES.get(safe)
    if cls is None:
        cls = type(safe, (ReplayedProviderError,), {})
        _REPLAYED_CLASSES[safe] = cls
    return cls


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
        exact, wildcard = (stage, sha), (stage, "*")
        key = exact if exact in self._by_key else wildcard if wildcard in self._by_key else None
        if key is None:
            raise ReplayMiss(
                f"no recorded call for stage={stage!r} prompt_sha={sha[:12]}; the pipeline "
                "sent a prompt the fixture never saw"
            )
        bucket = self._by_key[key]
        if not bucket:
            raise ReplayExhausted(
                f"stage={stage!r} prompt_sha={sha[:12]} was called more times than recorded"
            )
        call = bucket.pop(0)
        outcome = str(call.get("outcome") or "completed")
        if outcome == "timeout":
            raise TimeoutError(
                f"replayed timeout at stage {stage} after {call.get('latency_ms', 0)} ms"
            )
        if outcome in {"truncated", "invalid_output", "provider_error", "degenerate"}:
            from app.features.plan_generation.domain.errors import (
                DegenerateOutputError,
                ToolCallMissingError,
            )

            message = f"replayed {outcome} at stage {stage}: {call.get('error_class') or ''}"
            err: Exception
            if outcome == "degenerate":
                # A degenerate row's response_json is its partial diagnostic
                # text, never an answer, so it replays as the failure it recorded.
                err = DegenerateOutputError(message)
            elif outcome == "truncated":
                err = ToolCallMissingError(message, code="LLM_TRUNCATED")
            elif outcome == "invalid_output":
                # A billed answer that was not a complete structured object
                # (not JSON, not an object, incomplete for a reason other than
                # the ceiling): not a truncation (C4-5).
                err = ToolCallMissingError(message)
            else:
                err = _replayed_class(str(call.get("error_class") or ""))(message)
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
