"""OM-40: the author's cacheable prefix does not depend on reasoning effort.

Live A3b: the uz-cyrl author call (effort high) read 0 cached tokens where the
en/uz-cyrl calls at effort medium read 7,623 (n=1, inferred). The engine-side
half of that question is answerable offline: everything the engine sends that
forms the cached prefix (model, instructions, schema, prompt_cache_key) must be
byte-identical whether the case raised the author's effort or not. Whether the
provider partitions its cache by effort is a provider property that only a live
paired measurement can show.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client,
    _request,
    _response,
)


@pytest.mark.asyncio
async def test_effort_changes_nothing_in_the_cacheable_prefix():
    sent = []
    for effort in ("medium", "high"):
        client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
        provider = OpenAILLMProvider(client=client, model="gpt-5.5", api_key="test")
        await provider.call_with_tool(replace(_request(), thinking_effort=effort))
        sent.append(client.responses.kwargs)

    medium, high = sent
    assert (medium["reasoning"], high["reasoning"]) == ({"effort": "medium"}, {"effort": "high"})
    for field in ("model", "instructions", "text", "prompt_cache_key"):
        assert medium[field] == high[field], field
