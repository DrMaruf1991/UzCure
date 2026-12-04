"""No-network doubles for the streamed OpenAI Responses call.

The adapter consumes `responses.create(..., stream=True)`: visible text as
`response.output_text.delta` events, then one terminal event that carries the
whole `Response` object. `stream_of(response)` turns the `Response` double a
test already builds into exactly that sequence, so a test that used to return
the object from a non-streamed `create()` still asserts on the same object.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable

_TERMINAL = {
    "completed": "response.completed",
    "incomplete": "response.incomplete",
    "failed": "response.failed",
}


def text_deltas(text: str, size: int = 7) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)]


class FakeResponseStream:
    """An async iterator of stream events with the AsyncStream close contract."""

    def __init__(self, events: Iterable[Any], *, request_id: str | None = None):
        self._events = iter(events)
        self.consumed = 0
        self.closed = False
        self.response = SimpleNamespace(
            headers={"x-request-id": request_id} if request_id else {}, request=None
        )

    def __aiter__(self) -> "FakeResponseStream":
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


def delta_event(text: str) -> Any:
    return SimpleNamespace(type="response.output_text.delta", delta=text)


def terminal_event(response: Any) -> Any:
    status = str(getattr(response, "status", None) or "completed")
    return SimpleNamespace(type=_TERMINAL.get(status, "response.failed"), response=response)


def stream_of(response: Any, *, chunk: int = 7, request_id: str | None = None) -> FakeResponseStream:
    """The streamed form of one `Response`: its visible text in deltas, then the
    terminal event carrying the very same object."""
    text = str(getattr(response, "output_text", "") or "")
    events = [delta_event(part) for part in text_deltas(text, chunk)]
    events.append(terminal_event(response))
    return FakeResponseStream(events, request_id=request_id)


def respond(kwargs: dict[str, Any], response: Any) -> Any:
    """What a fake `responses.create(**kwargs)` returns for this request."""
    assert kwargs.get("stream") is True, "the adapter must stream the Responses call"
    return stream_of(response)
