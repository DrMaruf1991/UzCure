"""uvicorn for the failure-injection gate, with faults at the provider boundary.

    python -m tests.gates._fault_server --host 127.0.0.1 --port 8123 \
        [--fault KIND:STAGE[:TIMES]]... [--fast-leases]

KIND is timeout | rate_limit | server_error | truncated | malformed | slow. A fault
fires on the first TIMES calls (default 1) whose generation_stage is STAGE, counted
per process; later calls reach the LLM_FIXTURE_MODE provider. `slow` sleeps 30 s
first, which is how the SIGTERM, DB-pause and zombie tests catch a job mid-layer.

The exceptions are the ones the funded provider raises, so recovery code sees
exactly what production would show it. --fast-leases shortens the heartbeat, the
stale threshold and the stuck-job sweep so a stopped worker is detected in seconds.
Everything is patched in this test-only process; production code has no fault hook.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from collections import Counter
from typing import Any

import httpx
import openai
import uvicorn

_VENDOR = httpx.Request("POST", "https://api.openai.com/v1/responses")  # never sent
KINDS = frozenset({"timeout", "rate_limit", "server_error", "truncated", "malformed", "slow"})
_SLOW_SECONDS = 30.0
_SEEN: Counter[str] = Counter()


def _fault(kind: str, stage: str) -> BaseException:
    from app.features.plan_generation.domain.errors import ToolCallMissingError

    if kind == "timeout":
        return TimeoutError(f"injected deadline at stage {stage}")
    if kind == "rate_limit":
        response = httpx.Response(429, headers={"retry-after": "1"}, request=_VENDOR)
        return openai.RateLimitError("injected 429", response=response, body=None)
    if kind == "server_error":
        return openai.InternalServerError(
            "injected 503", response=httpx.Response(503, request=_VENDOR), body=None
        )
    if kind == "truncated":
        # What the funded adapter raises for an answer cut at its ceiling
        # (candidate_recovery: code LLM_TRUNCATED); any other ToolCallMissingError
        # is invalid output, not a truncation (call_ledger, C4-5).
        error = ToolCallMissingError(f"injected truncation at stage {stage}", code="LLM_TRUNCATED")
        error.usage = {
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_tokens": 0,
            "reasoning_tokens": 0,
            "estimated_cost_usd": 0.0,
            "latency_ms": 0,
            "model": "local-fixture",
            "provider": "local-fixture",
        }
        return error
    raise ValueError(f"unknown fault kind {kind!r}")


def install(faults: dict[str, tuple[str, int]]) -> None:
    from app.features.plan_generation.application.ports import LLMResponse
    from app.features.plan_generation.infrastructure import fixture_provider

    original = fixture_provider.FixtureLLMProvider.call_with_tool

    async def call_with_tool(self: Any, req: Any) -> Any:
        stage = str(getattr(req, "generation_stage", None) or "unattributed")
        _SEEN[stage] += 1
        kind, times = faults.get(stage, ("", 0))
        if _SEEN[stage] <= times:
            # In production every fault below happens AFTER the adapter reserved
            # the request on its ledger row (openai_provider): reserve first, as
            # the stand-in's own path does, so the ledger the gate leaves is one
            # production could leave.
            await fixture_provider.reserve_like_the_adapter(req)
            if kind == "slow":
                await asyncio.sleep(_SLOW_SECONDS)
            elif kind == "malformed":
                # A completed call whose JSON does not fit the tool schema.
                return LLMResponse(
                    tool_input={},
                    raw_text="{}",
                    input_tokens=0,
                    output_tokens=0,
                    cache_read_tokens=0,
                    cache_creation_tokens=0,
                    latency_ms=0,
                    model=fixture_provider.PROVIDER_NAME,
                    estimated_cost_usd=0.0,
                    truncated=False,
                    stop_reason="completed",
                    provider=fixture_provider.PROVIDER_NAME,
                    reasoning_tokens=0,
                )
            else:
                raise _fault(kind, stage)
        return await original(self, req)

    fixture_provider.FixtureLLMProvider.call_with_tool = call_with_tool


def fast_leases() -> None:
    """Must run BEFORE app.main is imported: worker, recovery and job_repo bind these by name."""
    from app.features.plan_generation.jobs import identity

    for name, seconds in (("HEARTBEAT_INTERVAL_SECONDS", 1), ("HEARTBEAT_STALE_SECONDS", 5)):
        assert hasattr(identity, name), f"identity.{name} moved; update --fast-leases with it"
        setattr(identity, name, seconds)


def parse_faults(specs: list[str]) -> dict[str, tuple[str, int]]:
    """A mistyped kind would fail at call time as an ordinary provider_error, and
    pass the gate that meant to inject it; both mistakes are refused here."""
    faults = {}
    for spec in specs:
        kind, stage, *times = spec.split(":")
        if kind not in KINDS:
            raise ValueError(f"unknown fault kind {kind!r}; one of {sorted(KINDS)}")
        if stage in faults:
            raise ValueError(f"a second --fault for stage {stage}")
        faults[stage] = (kind, int(times[0]) if times else 1)
    return faults


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--fault", action="append", default=[], metavar="KIND:STAGE[:TIMES]")
    parser.add_argument("--fast-leases", action="store_true")
    args = parser.parse_args(argv)
    # Faults wrap the fixture leaf only; without fixture mode this would serve real providers.
    if os.environ.get("LLM_FIXTURE_MODE", "").strip().lower() not in {"1", "true", "yes", "on"}:
        parser.error("LLM_FIXTURE_MODE is not on; the fault server runs offline only")
    try:
        faults = parse_faults(args.fault)
    except ValueError as exc:
        parser.error(str(exc))
    if args.fast_leases:
        fast_leases()
    install(faults)

    import app.main
    from app.features.plan_generation.jobs import worker

    if args.fast_leases:
        worker._STUCK_SWEEP_INTERVAL_SECONDS = 2.0
    uvicorn.run(app.main.app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
