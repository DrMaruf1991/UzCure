"""LM-12 / L-11: no sampling knob that the adapter silently drops.

`LLMRequest.temperature` (default 0.0) and `LLM_TEMPERATURE=0.0` read as "Call 1
is deterministic". Neither reached the wire: the Responses adapter never sends a
temperature, and the Responses API has no `seed` parameter at all (openai SDK
2.21 `AsyncResponses.create` signature), so the field promised a control the
engine does not have. The field is removed; the adapter's request is pinned.
Run-to-run variance of the routed reasoning models is therefore a property to be
measured and bounded by verification, not a parameter to set.
"""

from __future__ import annotations

import dataclasses
import inspect

from app.features.plan_generation.application.ports import LLMRequest


def test_the_request_contract_has_no_temperature_field():
    assert "temperature" not in {f.name for f in dataclasses.fields(LLMRequest)}


def test_the_responses_api_offers_no_seed():
    from openai.resources.responses import AsyncResponses

    assert "seed" not in inspect.signature(AsyncResponses.create).parameters


def test_the_adapter_sends_no_sampling_parameter():
    from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider

    src = inspect.getsource(OpenAILLMProvider._call_with_observation)
    assert "temperature=" not in src and "seed=" not in src
