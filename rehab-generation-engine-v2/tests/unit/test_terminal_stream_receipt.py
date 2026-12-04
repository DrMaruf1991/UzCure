import asyncio
import json
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.unit.test_candidate_durable_recovery import request, MemoryCheckpoint, no_sleep
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _response


class TerminalStream:
    def __init__(self, tail_fault):
        self.tail_fault = tail_fault
        self.index = 0
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        self.index += 1
        if self.index == 1:
            return SimpleNamespace(type='response.completed', response=_response({'facts': ['completed paid answer']}))
        if self.tail_fault:
            raise TimeoutError('Transport timed out after terminal completed response')
        raise StopAsyncIteration

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_completed_terminal_response_is_not_rebought_after_eof_timeout():
    streams = []

    async def create(**kwargs):
        stream = TerminalStream(tail_fault=not streams)
        streams.append(stream)
        return stream

    leaf = OpenAILLMProvider(client=SimpleNamespace(responses=SimpleNamespace(create=create)),
                             model='gpt-5.6-sol', api_key='test')
    answer = await CandidateRecoveryProvider(leaf, MemoryCheckpoint(), sleep=no_sleep).call_with_tool(request())
    assert answer.tool_input == {'facts': ['completed paid answer']}
    assert len(streams) == 1, 'A completed terminal response was dropped and purchased again'
    assert streams[0].closed


@pytest.mark.asyncio
async def test_actual_sdk_keeps_completed_answer_when_http_stream_closes_without_eof():
    from openai import AsyncOpenAI
    received = []

    async def handle(reader, writer):
        headers = await reader.readuntil(b'\r\n\r\n')
        length = next(int(line.split(b':', 1)[1]) for line in headers.split(b'\r\n')
                      if line.lower().startswith(b'content-length:'))
        received.append(json.loads(await reader.readexactly(length)))
        response = _response({'facts': ['completed paid answer']})
        response.output = [{
            'type': 'message', 'id': 'msg_fixture', 'status': 'completed',
            'role': 'assistant', 'content': [{
                'type': 'output_text', 'text': response.output_text, 'annotations': [],
            }],
        }]
        event = json.dumps({'type': 'response.completed', 'sequence_number': 0,
                            'response': response}, default=vars)
        chunk = ('event: response.completed\ndata: ' + event + '\n\n').encode()
        writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n'
                     b'Transfer-Encoding: chunked\r\n\r\n')
        writer.write(f'{len(chunk):x}\r\n'.encode() + chunk + b'\r\n')
        await writer.drain()
        # The answer is complete. The unrelated HTTP trailing chunk is lost.
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]
    client = AsyncOpenAI(api_key='isolated-fixture', max_retries=0,
                         base_url=f'http://127.0.0.1:{port}/v1')
    try:
        leaf = OpenAILLMProvider(client=client, model='gpt-5.6-sol', api_key='test')
        answer = await CandidateRecoveryProvider(leaf, MemoryCheckpoint(), sleep=no_sleep).call_with_tool(request())
        assert answer.tool_input == {'facts': ['completed paid answer']}
        assert len(received) == 1
        assert answer.output_tokens == 4639
    finally:
        await client.close()
        server.close()
        await server.wait_closed()
