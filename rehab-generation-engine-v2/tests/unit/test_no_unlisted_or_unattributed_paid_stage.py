"""HX A0.1 / F3a / D-10 / F3b / H3: no unlisted paid stage, no paid readiness
interpretation, and every recorded call is attributed by its own request.

Forensic history: calls ran under stage names no ledger listed (link_repair,
phase_evidence_query, evidence_query_translation), a readiness endpoint bought
an interpretation outside any generation, and stages were attributed to calls
by trace time windows, which misattributed overlapping calls. The stage-literal
gate itself lives in test_only_c1_stage_labels_reach_a_provider.py; this file
pins the other two properties.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.features.plan_generation.application import spend_ledger
from app.features.plan_generation.application.ports import LLMRequest, LLMResponse


def test_no_route_buys_a_readiness_interpretation():
    from app.features.plan_generation.api.routes import router

    paths = {getattr(route, "path", "") for route in router.routes}
    assert not [p for p in paths if "readiness" in p.lower()], paths


def test_each_call_is_attributed_by_its_own_request_stage(monkeypatch):
    """Two overlapping calls of different stages: each spend entry carries the
    stage its own request named, never one inferred from timing."""
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider

    class Leaf:
        async def call_with_tool(self, request):
            await asyncio.sleep(0.01 if request.generation_stage.startswith("verify") else 0.02)
            return LLMResponse(
                tool_input={"ok": True}, raw_text="", input_tokens=1, output_tokens=1,
                cache_read_tokens=0, cache_creation_tokens=0, latency_ms=1,
                estimated_cost_usd=0.001, model="m",
            )

    async def pending(self, ctx, index, stage, sha, request, **kwargs):
        return index

    async def finalise(self, *args, **kwargs):
        return None

    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.application.spend_ledger import SpendTrackingLLMProvider

    monkeypatch.setattr(RecordingLLMProvider, "_insert_pending", pending)
    monkeypatch.setattr(RecordingLLMProvider, "_finalise", finalise)
    calls_token = spend_ledger._CALLS.set([])
    ctx_token = call_ledger._CONTEXT.set({"job_id": "attr", "attempt_no": 1, "next_index": 0})
    try:
        provider = RecordingLLMProvider(SpendTrackingLLMProvider(Leaf()), provider_name="openai")

        def req(stage):
            return LLMRequest(system=[], user_message=stage, tool_schema={}, tool_name="t",
                              generation_stage=stage)

        async def both():
            await asyncio.gather(
                provider.call_with_tool(req("author_grounded_rehabilitation_plan")),
                provider.call_with_tool(req("verify_complete_artifact")),
            )

        asyncio.run(both())
        stages = sorted(entry["generation_stage"] for entry in spend_ledger.totals()["call_entries"])
    finally:
        spend_ledger._CALLS.reset(calls_token)
        call_ledger._CONTEXT.reset(ctx_token)
    assert stages == ["author_grounded_rehabilitation_plan", "verify_complete_artifact"]
