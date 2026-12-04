"""UA-11, AGENT-E E-10: a provider request id learned at stream open is never lost.

The id is what reconciles a possibly billed call against the vendor's records.
ProviderObservation learns it when the stream opens (RC-2) and its own contract
says a later event keeps it unless it brings a better one. Two later events
overwrote it with None (provider_observation.py, `raised` and `returned`):

1. an `openai.APIStatusError` raised after the stream opened whose response
   carried no x-request-id header (`error.request_id` is None);
2. a returned Response whose `_request_id` is present but not a well-formed id
   (the sanitiser maps it to None, "invalid").

With openai 2.21.0 a mid-stream failure is a plain APIError, so (1) needs an
SDK double; the adapter contract does not depend on the SDK version. Driven
through the real OpenAILLMProvider with no-network doubles of the streamed call.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import openai
import pytest

from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.openai_stream_fakes import (
    FakeResponseStream,
    delta_event,
    stream_of,
)
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _request,
    _response,
)

OPENED_ID = "req_opened_stream_id"


class _StreamThenStatusError(FakeResponseStream):
    async def __anext__(self):
        if self.consumed == 0:
            self.consumed += 1
            return delta_event("{")
        request = httpx.Request("POST", "https://api.openai.com/v1/responses")
        raise openai.APIStatusError(
            "stream failed", response=httpx.Response(500, request=request), body=None
        )


@pytest.mark.asyncio
async def test_a_status_error_without_an_id_keeps_the_stream_id():
    async def create(**kwargs):
        return _StreamThenStatusError([], request_id=OPENED_ID)

    provider = OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
    )
    with pytest.raises(openai.APIStatusError) as caught:
        await provider.call_with_tool(_request())
    data = caught.value.provider_observation
    assert data["provider_request_id"] == OPENED_ID
    assert data["provider_request_id_state"] == "reported"


@pytest.mark.asyncio
async def test_a_malformed_returned_id_keeps_the_stream_id():
    response = _response({"required_value": "synthetic"})
    response._request_id = "not a request id\r\n"

    async def create(**kwargs):
        return stream_of(response, request_id=OPENED_ID)

    provider = OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
    )
    result = await provider.call_with_tool(_request())
    assert result.provider_observation["provider_request_id"] == OPENED_ID
    assert result.provider_observation["provider_request_id_state"] == "reported"


@pytest.mark.asyncio
async def test_a_status_error_with_its_own_id_still_reports_it():
    """Control: a status error refused before any stream carries the only id there is."""
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    error = openai.APIStatusError(
        "refused",
        response=httpx.Response(503, request=request, headers={"x-request-id": "req_503"}),
        body=None,
    )

    async def create(**kwargs):
        raise error

    provider = OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
    )
    with pytest.raises(openai.APIStatusError):
        await provider.call_with_tool(_request())
    assert error.provider_observation["provider_request_id"] == "req_503"


def test_a_better_id_still_replaces_a_missing_one():
    from app.features.plan_generation.infrastructure.provider_observation import (
        ProviderObservation,
    )

    observation = ProviderObservation()
    observation.enter({})
    observation.stream_opened(None)
    observation.returned(SimpleNamespace(_request_id="req_from_response"))
    data = observation.finish()
    assert (data["provider_request_id"], data["provider_request_id_state"]) == (
        "req_from_response",
        "reported",
    )
