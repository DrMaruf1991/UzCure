import asyncio

from app.features.plan_generation.application import spend_ledger


class _Response:
    input_tokens = 3600
    output_tokens = 14008
    cache_read_tokens = 0
    reasoning_tokens = 0
    estimated_cost_usd = 0.1753
    latency_ms = 223608
    model = "gpt-5.6-terra"


class _Provider:
    async def call_with_tool(self, request):
        return _Response()

    async def preflight(self):
        return {"ok": True}

    def get_status_map(self):
        return {"openai": {"state": "closed"}}


def test_provider_boundary_accounts_every_successful_response_once():
    assert hasattr(spend_ledger, "SpendTrackingLLMProvider")
    wrapped = spend_ledger.SpendTrackingLLMProvider(_Provider())
    spend_ledger.begin()

    asyncio.run(wrapped.call_with_tool(object()))

    assert spend_ledger.totals() == {
        "calls": 1,
        # G1: calls that RAISED (timeout, truncation, provider error) are booked
        # separately via record_aborted(); none here.
        "aborted_calls": 0,
        "physical_calls": 1,
        "unknown_usage_calls": 0,
        "estimated_usage_calls": 0,  # OM-3: none of these is a reserved estimate
        "cost_is_partial": False,
        "call_entries": [
            {
                "physical_call_id": None,
                "input_tokens": 3600,
                "output_tokens": 14008,
                "cache_read_tokens": 0,
                "reasoning_tokens": 0,
                "estimated_cost_usd": 0.1753,
                "latency_ms": 223608,
                "model": "gpt-5.6-terra",
                # RC-46: the request here is a bare object() with no
                # generation_stage, so it buckets as "unattributed" -- counted,
                # never dropped, so by_stage still reconciles with the totals.
                "generation_stage": "unattributed",
            }
        ],
        "by_stage": {
            "unattributed": {
                "calls": 1,
                "pending_calls": 0,
                "physical_calls": 1,
                "unknown_usage_calls": 0,
                "estimated_usage_calls": 0,
                "usage_is_estimated": False,
                "cost_is_partial": False,
                "input_tokens": 3600,
                "output_tokens": 14008,
                "cache_read_tokens": 0,
                "reasoning_tokens": 0,
                "latency_ms": 223608,
                "estimated_cost_usd": 0.1753,
            }
        },
        "input_tokens": 3600,
        "output_tokens": 14008,
        "cache_read_tokens": 0,
        "reasoning_tokens": 0,
        "estimated_cost_usd": 0.1753,
        "latency_ms": 223608,
        "model": "gpt-5.6-terra",
        "model_route": "gpt-5.6-terra",
    }
    assert asyncio.run(wrapped.preflight()) == {"ok": True}
    assert wrapped.get_status_map() == {"openai": {"state": "closed"}}
