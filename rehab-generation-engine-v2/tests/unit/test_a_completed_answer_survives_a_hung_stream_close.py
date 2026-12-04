"""A08-1: a completed, billed answer is never lost to the stream's close.

`_stream_response` used to close the HTTP stream in its `finally`, INSIDE the
`asyncio.wait_for(..., timeout=deadline_s)` that bounds the call. After the
terminal `response.completed` event the answer is complete and billed; a close
that then hangs (a half-open socket, a proxy holding the trailing chunk) ran the
call into its deadline, the adapter raised the per-call timeout, the completed
answer was discarded and the recovery layer bought the same call again.

The close is a transport courtesy after a terminal event, never part of the
answer: it runs outside the answer's deadline, bounded by its own short wait.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure import openai_provider
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _response
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint, no_sleep, request


class HungCloseStream:
    """Delivers a completed terminal response, then hangs on close()."""

    def __init__(self, hang: bool):
        self.hang = hang
        self.sent = False
        self.close_started = False
        self.closed = False
        self.response = SimpleNamespace(headers={}, request=None)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.sent:
            raise StopAsyncIteration
        self.sent = True
        return SimpleNamespace(
            type="response.completed", response=_response({"facts": ["completed paid answer"]})
        )

    async def close(self):
        self.close_started = True
        if self.hang:
            await asyncio.sleep(30)
        self.closed = True


@pytest.mark.asyncio
async def test_a_hung_close_after_completed_does_not_rebuy_the_answer(monkeypatch):
    monkeypatch.setattr(openai_provider, "_STREAM_CLOSE_TIMEOUT_S", 0.05, raising=False)
    streams: list[HungCloseStream] = []

    async def create(**kwargs):
        stream = HungCloseStream(hang=not streams)
        streams.append(stream)
        return stream

    leaf = OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)),
        model="gpt-5.6-sol",
        api_key="test",
    )
    short = replace(request(), deadline_s=0.3)
    answer = await asyncio.wait_for(
        CandidateRecoveryProvider(leaf, MemoryCheckpoint(), sleep=no_sleep).call_with_tool(short),
        timeout=10,
    )
    assert answer.tool_input == {"facts": ["completed paid answer"]}
    assert len(streams) == 1, "a completed answer was discarded and purchased again"
    assert streams[0].close_started, "the stream must still be closed to release the connection"


@pytest.mark.asyncio
async def test_an_aborted_stream_is_still_closed_inside_the_call():
    """The degenerate/abnormal path keeps closing before it raises: an aborted
    stream keeps generating and billing until its connection is closed."""
    closed = []

    class Erroring:
        response = SimpleNamespace(headers={}, request=None)

        def __aiter__(self):
            return self

        async def __anext__(self):
            return SimpleNamespace(type="error", message="boom", code="server_error", param=None)

        async def close(self):
            closed.append(True)

    async def create(**kwargs):
        return Erroring()

    leaf = OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)),
        model="gpt-5.6-sol",
        api_key="test",
    )
    with pytest.raises(Exception):
        await leaf.call_with_tool(request())
    assert closed == [True]
