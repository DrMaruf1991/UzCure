"""No-network doubles for the streamed Anthropic Messages call.

The adapter consumes `client.messages.create(..., stream=True)`: the raw SSE
events of anthropic SDK 0.117.0 (types/raw_message_stream_event.py):
message_start (model, id, usage), content_block_start/_delta/_stop (text_delta
for the answer, thinking_delta for reasoning), message_delta (stop_reason,
stop_details, cumulative usage) and message_stop. `message_events(...)` builds
exactly that sequence for one answer.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable


class FakeMessageStream:
    """An async iterator of stream events with the AsyncStream close contract."""

    def __init__(self, events: Iterable[Any], *, request_id: str | None = "req_fixture_1"):
        self._events = iter(events)
        self.consumed = 0
        self.closed = False
        self.response = SimpleNamespace(
            headers={"request-id": request_id} if request_id else {}, request=None
        )

    def __aiter__(self) -> "FakeMessageStream":
        return self

    async def __anext__(self) -> Any:
        if self.closed:
            raise StopAsyncIteration
        try:
            event = next(self._events)
        except StopIteration:
            raise StopAsyncIteration from None
        self.consumed += 1
        return event

    async def close(self) -> None:
        self.closed = True


def usage(**values: Any) -> Any:
    fields = dict(
        input_tokens=None,
        output_tokens=0,
        cache_read_input_tokens=None,
        cache_creation_input_tokens=None,
        output_tokens_details=None,
    )
    fields.update(values)
    return SimpleNamespace(**fields)


def message_events(
    text: str,
    *,
    model: str = "claude-sonnet-5-5",
    stop_reason: str = "end_turn",
    input_tokens: int = 3000,
    output_tokens: int = 900,
    cache_read: int = 0,
    cache_write: int = 0,
    thinking_tokens: int = 0,
    refusal_category: str | None = None,
    chunk: int = 7,
    stop: bool = True,
) -> list[Any]:
    start_usage = usage(
        input_tokens=input_tokens,
        output_tokens=1,
        cache_read_input_tokens=cache_read,
        cache_creation_input_tokens=cache_write,
    )
    events: list[Any] = [
        SimpleNamespace(
            type="message_start",
            message=SimpleNamespace(id="msg_fixture", model=model, usage=start_usage),
        ),
        SimpleNamespace(type="content_block_start", index=0, content_block=SimpleNamespace(type="thinking")),
        SimpleNamespace(type="content_block_delta", index=0, delta=SimpleNamespace(type="thinking_delta", thinking="")),
        SimpleNamespace(type="content_block_stop", index=0),
        SimpleNamespace(type="content_block_start", index=1, content_block=SimpleNamespace(type="text", text="")),
    ]
    for i in range(0, len(text), chunk):
        events.append(
            SimpleNamespace(
                type="content_block_delta",
                index=1,
                delta=SimpleNamespace(type="text_delta", text=text[i : i + chunk]),
            )
        )
    events.append(SimpleNamespace(type="content_block_stop", index=1))
    details = SimpleNamespace(type="refusal", category=refusal_category) if refusal_category else None
    events.append(
        SimpleNamespace(
            type="message_delta",
            delta=SimpleNamespace(stop_reason=stop_reason, stop_sequence=None, stop_details=details),
            usage=usage(
                output_tokens=output_tokens,
                output_tokens_details=SimpleNamespace(thinking_tokens=thinking_tokens),
            ),
        )
    )
    if stop:
        events.append(SimpleNamespace(type="message_stop"))
    return events


class FakeMessages:
    def __init__(self, scripts: list[Any]):
        self.scripts = list(scripts)
        self.calls: list[dict[str, Any]] = []
        self.streams: list[FakeMessageStream] = []

    async def create(self, **kwargs: Any) -> Any:
        assert kwargs.get("stream") is True, "the adapter must stream the Messages call"
        self.calls.append(kwargs)
        script = self.scripts.pop(0)
        if isinstance(script, BaseException):
            raise script
        stream = script if isinstance(script, FakeMessageStream) else FakeMessageStream(script)
        self.streams.append(stream)
        return stream


class FakeModels:
    def __init__(self, errors: dict[str, BaseException] | None = None):
        self.retrieved: list[str] = []
        self.errors = dict(errors or {})

    async def retrieve(self, model: str, **kwargs: Any) -> Any:
        self.retrieved.append(model)
        if model in self.errors:
            raise self.errors[model]
        return SimpleNamespace(id=model)


class FakeAnthropicClient:
    def __init__(self, *scripts: Any, model_errors: dict[str, BaseException] | None = None):
        self.messages = FakeMessages(list(scripts))
        self.models = FakeModels(model_errors)

    def with_options(self, **kwargs: Any) -> "FakeAnthropicClient":
        return self


def status_error(cls_name: str, status: int, message: str, *, headers: dict[str, str] | None = None) -> Any:
    """A real anthropic SDK status error, as the SDK raises it."""
    import anthropic
    import httpx

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status, request=request, headers=headers or {"request-id": "req_err_1"})
    cls = getattr(anthropic, cls_name)
    return cls(message, response=response, body={"type": "error", "error": {"type": "x", "message": message}})
