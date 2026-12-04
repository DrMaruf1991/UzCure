"""Sub-task LLM spend must be attributable to a clinic when one exists.

`llm_usage_logs.clinic_id` has existed since migration v942. The sub-task path
used to write every background LLM call with a NULL clinic. Attribution now
travels from `generate_subtask` to every physical request's ledger row
(app.services.llm_usage_ledger.attribution, D4).

The second test is the one that matters. `generate` accepts `**kwargs`, so a
tenancy argument forwarded to it would be swallowed without error and only the
attribution quietly lost; it is asserted directly.
"""

import asyncio
import types

import app.services.llm_router as llm_router
from app.services import llm_usage_ledger


def test_a_clinic_scoped_subtask_attributes_its_spend(monkeypatch):
    captured = {}

    def fake_insert(provider, model, who):
        captured.update(who)
        return 1

    monkeypatch.setattr(llm_usage_ledger, "_insert_pending", fake_insert)
    monkeypatch.setattr(llm_usage_ledger, "_finalise", lambda row_id, values: None)

    class _Router(llm_router.LLMRouter):
        def __init__(self):  # bypass provider construction
            pass

        async def generate(self, *args, **kwargs):
            async def send():
                return types.SimpleNamespace(usage=None)

            return await llm_usage_ledger.ledger_call("openai", "m", send, usage=lambda r: (None, None))

    asyncio.run(_Router().generate_subtask(prompt="p", clinic_id=77, patient_id=9))
    assert captured["clinic_id"] == 77, "sub-task spend was not attributed to its clinic"
    assert captured["patient_id"] == 9
    assert captured["endpoint"] == "subtask"


def test_tenancy_arguments_never_reach_the_provider_call(monkeypatch):
    seen = {}

    class _Router(llm_router.LLMRouter):
        def __init__(self):  # bypass provider construction
            pass

        async def generate(self, *args, **kwargs):
            seen.update(kwargs)
            return types.SimpleNamespace(
                provider="openai", model="m", input_tokens=0, output_tokens=0,
                latency_ms=0, estimated_cost_usd=0.0,
            )

    asyncio.run(_Router().generate_subtask(prompt="p", clinic_id=77, patient_id=9))

    assert "clinic_id" not in seen, "clinic_id leaked into the provider call kwargs"
    assert "patient_id" not in seen, "patient_id leaked into the provider call kwargs"
