"""The streamed Responses call and its degeneration watchdog (job f02805cf).

Staging, 2026-10-01: the author call of job f02805cf produced 36,590 output
tokens, its whole ceiling, in 156 s and failed LLM_TRUNCATED. Its stored
partial output (156,264 chars) is valid JSON for 1,693 characters and then one
whitespace window repeated to the ceiling: the documented strict-structured-
output loop (openai/openai-node#1185). The call was not streamed, so nothing
was observed until the ceiling ended it.

The doubles below reproduce that answer without a network. Each fake client
serves either transport: streamed (`stream=True`, the fixed adapter) or one
non-streamed `Response` (the adapter before the fix), and counts how many
characters the "provider" had to generate before the adapter stopped it.
Literal values are used where a module constant would not exist before the
fix, so this file reproduces the defect when run against the old adapter.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.openai_stream_fakes import (
    FakeResponseStream,
    delta_event,
    stream_of,
    terminal_event,
)
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _request,
    _response,
)

# The shape measured on job f02805cf.
_OPEN = '{"required_value": "synthetic", "exercises": [{"name": "'
_PREFIX = _OPEN + "x" * (1693 - len(_OPEN) - 4) + '"}, '  # 1,693 chars of valid JSON
_WINDOW = "    \t \n       \t \n" + " " * 26 + "\t \n" + " " * 13  # 60 whitespace chars
_TOTAL_CHARS = 156_264
_CEILING_TOKENS = 36_590
# The loop's own rate: 156,264 chars / 36,590 tokens at the fastest measured
# 187 tokens/s. The non-streamed call therefore held the generation for at
# least 156,264 / 799 = 196 s of provider time (the job measured 156 s).
_CHARS_PER_SECOND = _TOTAL_CHARS / _CEILING_TOKENS * 187


class _ProviderClock:
    """The generation-deadline clock, advanced by provider-side generation."""

    def __init__(self):
        self.offset = 0.0

    def monotonic(self) -> float:
        return time.monotonic() + self.offset

    def generated(self, chars: int) -> None:
        self.offset += chars / _CHARS_PER_SECOND


def _degenerate_text() -> Iterator[str]:
    """The provider side of the loop: valid JSON start, then whitespace forever,
    until the token ceiling stops it at 156,264 characters."""
    yield _PREFIX
    produced = len(_PREFIX)
    while produced < _TOTAL_CHARS:
        piece = _WINDOW[: _TOTAL_CHARS - produced]
        produced += len(piece)
        yield piece


def _degenerate_final(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        model="gpt-6-sol",
        status="incomplete",
        incomplete_details=SimpleNamespace(reason="max_output_tokens"),
        output_text=text,
        usage=SimpleNamespace(
            input_tokens=21_000,
            output_tokens=_CEILING_TOKENS,
            input_tokens_details=SimpleNamespace(cached_tokens=0),
            output_tokens_details=SimpleNamespace(reasoning_tokens=1_200),
        ),
    )


class _ScriptedResponses:
    """`responses.create` serving one scripted attempt per call, either way."""

    def __init__(
        self,
        script: list[str],
        *,
        first_delta_delay_s: float = 0.0,
        clock: _ProviderClock | None = None,
    ):
        self.clock = clock
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []
        self.generated_chars = 0
        self.streams: list[FakeResponseStream] = []
        self.first_delta_delay_s = first_delta_delay_s

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        attempt = self.script.pop(0)
        if attempt == "degenerate":
            pieces = _degenerate_text()
            final_of = _degenerate_final
        else:
            final = _response({"required_value": "synthetic plan"})
            pieces = iter([final.output_text[i : i + 5] for i in range(0, len(final.output_text), 5)])
            final_of = lambda _text, final=final: final  # noqa: E731
        if not kwargs.get("stream"):
            # The non-streamed transport: the provider generates the whole
            # answer before anything is returned.
            text = "".join(pieces)
            self._generated(len(text))
            return final_of(text)
        return self._stream(pieces, final_of)

    def _generated(self, chars: int) -> None:
        self.generated_chars += chars
        if self.clock is not None:
            self.clock.generated(chars)

    def _stream(self, pieces, final_of):
        owner = self
        delay = self.first_delta_delay_s

        class _Lazy(FakeResponseStream):
            def __init__(self):
                super().__init__([], request_id="req_stream_header")
                self._parts: list[str] = []
                self._done = False
                self._first = True

            async def __anext__(self):
                if self.closed or self._done:
                    raise StopAsyncIteration
                if self._first and delay:
                    await asyncio.sleep(delay)
                self._first = False
                try:
                    piece = next(pieces)
                except StopIteration:
                    self._done = True
                    return terminal_event(final_of("".join(self._parts)))
                owner._generated(len(piece))
                self._parts.append(piece)
                self.consumed += 1
                return delta_event(piece)

        stream = _Lazy()
        self.streams.append(stream)
        return stream


def _client(script, **kwargs):
    return SimpleNamespace(responses=_ScriptedResponses(script, **kwargs))


# --- (a) the defect, and the fix --------------------------------------------


@pytest.mark.asyncio
async def test_a_whitespace_loop_is_aborted_within_two_kilobytes_not_at_the_ceiling():
    """Before the fix this call let the provider generate all 156,264 chars
    and failed LLM_TRUNCATED. Now the stream is aborted as soon as the run
    reaches its bound, and the failure is typed and retryable."""
    client = _client(["degenerate"])
    started = time.monotonic()
    with pytest.raises(Exception) as caught:
        await OpenAILLMProvider(client=client, api_key="test").call_with_tool(_request())
    elapsed = time.monotonic() - started

    error = caught.value
    assert getattr(error, "code", None) == "LLM_DEGENERATE_OUTPUT", (
        f"{type(error).__name__}({getattr(error, 'code', None)}) after the provider "
        f"generated {client.responses.generated_chars} chars"
    )
    # Bounded: the valid prefix, the 1,024-char run and at most one window.
    assert client.responses.generated_chars <= len(_PREFIX) + 1024 + len(_WINDOW)
    assert client.responses.generated_chars < _TOTAL_CHARS // 50
    assert elapsed < 5.0
    # The stream's connection is released, which is what stops the provider.
    assert client.responses.streams[0].closed is True
    # The partial text travels as a diagnostic artifact, never as an answer.
    artifact = error.response_artifact
    assert artifact["degenerate"] is True
    assert artifact["partial_output_text"].startswith(_PREFIX)
    assert artifact["whitespace_run"] >= 1024
    assert artifact["partial_output_text"][len(_PREFIX) :].strip() == ""
    # Usage: only what is known. No provider usage event arrived, so no token
    # count is invented; the ledger keeps tokens unknown as for a timeout.
    assert error.usage["provider"] == "openai" and error.usage["model"]
    assert "output_tokens" not in error.usage and "input_tokens" not in error.usage
    assert error.usage["latency_ms"] >= 0
    observation = error.provider_observation
    assert observation["stream_end"] == "degenerate_abort"
    assert observation["stream_max_whitespace_run"] >= 1024
    assert observation["provider_request_id"] == "req_stream_header"


@pytest.mark.asyncio
async def test_a_degenerate_answer_is_aborted_early_and_never_reissued(monkeypatch):
    """The generation clock advances with what the provider generates. Before
    the fix the loop held the call for its whole ceiling. Now the abort leaves
    the budget almost whole - and under the three-call contract (owner,
    2026-10-09) the call is still never re-issued: one physical call, the
    failure raised by its own code, even with a funded retry and a provider
    that would have answered."""
    from app.features.plan_generation.application import dispatch_budget
    from app.features.plan_generation.application.candidate_recovery import (
        CandidateRecoveryProvider,
    )

    clock = _ProviderClock()
    monkeypatch.setattr(dispatch_budget, "time", clock)
    client = _client(["degenerate", "complete"], clock=clock)

    async def no_sleep(_seconds):
        return None

    recovery = CandidateRecoveryProvider(
        OpenAILLMProvider(client=client, api_key="test"),
        None,
        sleep=no_sleep,
        generation_deadline_monotonic=clock.monotonic() + 180,
    )
    with pytest.raises(Exception) as caught:
        await asyncio.wait_for(recovery.call_with_tool(_request()), 30)
    assert getattr(caught.value, "code", None) == "LLM_DEGENERATE_OUTPUT", repr(caught.value)
    assert clock.offset < 5.0, f"the degenerate attempt held {clock.offset:.0f} s of budget"
    assert len(client.responses.calls) == 1  # one logical call, one physical
    assert client.responses.calls[0]["stream"] is True
    assert client.responses.streams[0].closed is True


@pytest.mark.asyncio
async def test_a_degenerate_answer_the_remaining_deadline_cannot_fund_is_reported_unretried():
    """Fifteen seconds left: the first attempt is funded (>= 10 s after the
    5 s reserve), the degenerate attempt then burns ~0.6 s, and what remains
    is below the smallest call the pipeline buys. One physical call, and the
    job reports the degenerate output by its own code."""
    from app.features.plan_generation.application.candidate_recovery import (
        CandidateRecoveryProvider,
    )
    from app.features.plan_generation.application.technical_failure import (
        technical_failure_summary,
    )
    from app.services.generation_episode import public_failure

    client = _client(["degenerate", "complete"], first_delta_delay_s=0.6)

    async def no_sleep(_seconds):
        return None

    recovery = CandidateRecoveryProvider(
        OpenAILLMProvider(client=client, api_key="test"),
        None,
        sleep=no_sleep,
        generation_deadline_monotonic=time.monotonic() + 15.3,
    )
    with pytest.raises(Exception) as caught:
        await recovery.call_with_tool(_request())
    assert len(client.responses.calls) == 1
    summary = technical_failure_summary(caught.value)
    assert summary["code"] == "LLM_DEGENERATE_OUTPUT"
    assert "degenerate output" in summary["message"]
    assert "retry later" not in summary["message"].lower()
    # Not the case's fault, so the doctor's retry is offered.
    assert public_failure("failed", "LLM_DEGENERATE_OUTPUT") == ("technical", True)


def test_the_retry_funding_rule_compares_the_remainder_with_the_failed_attempt():
    from app.features.plan_generation.application.candidate_recovery import (
        degenerate_retry_funded,
    )
    from app.features.plan_generation.domain.errors import DegenerateOutputError

    now = time.monotonic()
    error = DegenerateOutputError("synthetic", elapsed_s=40.0)
    request = SimpleNamespace(generation_deadline_monotonic=now + 5 + 60)
    assert degenerate_retry_funded(error, request) is True
    request = SimpleNamespace(generation_deadline_monotonic=now + 5 + 30)
    assert degenerate_retry_funded(error, request) is False
    quick = DegenerateOutputError("synthetic", elapsed_s=2.0)
    request = SimpleNamespace(generation_deadline_monotonic=now + 5 + 8)
    assert degenerate_retry_funded(quick, request) is False  # below MIN 10 s
    assert degenerate_retry_funded(error, SimpleNamespace(generation_deadline_monotonic=None))


# --- (b) a normal stream is byte-identical to the Response it carries ---------


@pytest.mark.asyncio
@pytest.mark.parametrize("chunk", [1, 7, 4096])
async def test_a_normal_stream_yields_exactly_what_the_response_object_says(chunk):
    from app.features.plan_generation.infrastructure import openai_provider as mod

    response = _response({"required_value": "ok", "defaulted_list": ["a", "b"]})
    response.service_tier = "default"
    response._request_id = "req_body"

    async def create(**kwargs):
        assert kwargs["stream"] is True
        return stream_of(response, chunk=chunk, request_id="req_header")

    result = await OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
    ).call_with_tool(_request())
    assert result.raw_text == response.output_text  # byte-identical
    assert result.tool_input == {"required_value": "ok", "defaulted_list": ["a", "b"]}
    assert (result.input_tokens, result.output_tokens, result.cache_read_tokens) == (
        3594,
        4639,
        1024,
    )
    assert result.reasoning_tokens == 516
    assert result.model == response.model and result.stop_reason == "completed"
    assert result.estimated_cost_usd == mod._estimate_cost(
        "gpt-5.6-terra", 3594, 4639, 1024, cache_write_tokens=0, service_tier="default"
    )
    observation = result.provider_observation
    # The Response's own request id wins, exactly as on the non-streamed call.
    assert observation["provider_request_id"] == "req_body"
    assert observation["returned_service_tier"] == "default"
    assert observation["stream_end"] == "completed"
    assert observation["stream_output_chars"] == len(response.output_text)
    assert observation["stream_output_deltas"] == -(-len(response.output_text) // chunk)


@pytest.mark.asyncio
async def test_a_streamed_truncation_keeps_its_code_usage_and_partial_text():
    """LLM_TRUNCATED is unchanged: the response.incomplete event carries the
    same Response, so the code, the billed usage and the artifact are equal."""
    response = SimpleNamespace(
        model="gpt-5.6-terra",
        status="incomplete",
        incomplete_details=SimpleNamespace(reason="max_output_tokens"),
        output_text='{"required_value": "cut of',
        usage=SimpleNamespace(
            input_tokens=3594,
            output_tokens=8192,
            input_tokens_details=SimpleNamespace(cached_tokens=0),
            output_tokens_details=SimpleNamespace(reasoning_tokens=8000),
        ),
    )

    async def create(**kwargs):
        return stream_of(response)

    with pytest.raises(Exception) as caught:
        await OpenAILLMProvider(
            client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
        ).call_with_tool(_request())
    assert caught.value.code == "LLM_TRUNCATED"
    assert caught.value.usage["output_tokens"] == 8192
    assert caught.value.usage["reasoning_tokens"] == 8000
    assert caught.value.response_artifact == {
        "truncated": True,
        "partial_output_text": '{"required_value": "cut of',
    }
    assert caught.value.provider_observation["stream_end"] == "incomplete"


@pytest.mark.asyncio
async def test_a_stream_without_a_terminal_event_is_a_connection_failure_not_an_answer():
    import openai

    async def create(**kwargs):
        return FakeResponseStream([delta_event('{"required_value": "o')])

    with pytest.raises(openai.APIConnectionError) as caught:
        await OpenAILLMProvider(
            client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
        ).call_with_tool(_request())
    assert caught.value.provider_observation["stream_end"] == "none"


@pytest.mark.asyncio
async def test_a_stream_error_event_raises_the_sdk_api_error():
    import openai

    async def create(**kwargs):
        return FakeResponseStream(
            [SimpleNamespace(type="error", code="server_error", message="boom", param=None)]
        )

    with pytest.raises(openai.APIError) as caught:
        await OpenAILLMProvider(
            client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
        ).call_with_tool(_request())
    assert caught.value.provider_observation["stream_end"] == "error"


# --- (c) a long, ordinarily indented answer is never aborted ------------------


def _deep(level: int) -> Any:
    if level == 0:
        return {"text": "word " * 40, "padded": "a" + " " * 700 + "b"}
    return {"items": [_deep(level - 1) for _ in range(3)], "note": "n" * 30}


@pytest.mark.asyncio
@pytest.mark.parametrize("indent", [2, 8, "\t"])
async def test_a_long_indented_answer_is_not_aborted(indent):
    payload = {"required_value": "long", "defaulted_list": ["x"] * 50, "plan": _deep(5)}
    text = json.dumps(payload, indent=indent) + "\n" * 300
    assert len(text) > 200_000
    response = _response({"required_value": "long"})
    response.output_text = text

    async def create(**kwargs):
        return stream_of(response, chunk=16)

    schema_request = _request()
    result = await OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
    ).call_with_tool(schema_request)
    assert result.raw_text == text
    assert result.tool_input["required_value"] == "long"
    assert result.provider_observation["stream_end"] == "completed"
    assert result.provider_observation["stream_max_whitespace_run"] < 1024


@pytest.mark.asyncio
@pytest.mark.parametrize("run,aborted", [(1023, False), (1024, True)])
async def test_the_bound_is_exact_across_delta_boundaries(run, aborted):
    from app.features.plan_generation.infrastructure.openai_provider import (
        _DEGENERATE_WHITESPACE_RUN,
    )

    assert _DEGENERATE_WHITESPACE_RUN == 1024
    text = '{"required_value": "ok"' + " \n\t\r" * (run // 4) + " " * (run % 4) + "}"
    response = _response({"required_value": "ok"})
    response.output_text = text

    async def create(**kwargs):
        return stream_of(response, chunk=5)

    provider = OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
    )
    if aborted:
        with pytest.raises(Exception) as caught:
            await provider.call_with_tool(_request())
        assert caught.value.code == "LLM_DEGENERATE_OUTPUT"
        assert caught.value.whitespace_run == 1024
    else:
        result = await provider.call_with_tool(_request())
        assert result.tool_input == {"required_value": "ok"}
        assert result.provider_observation["stream_max_whitespace_run"] == 1023


# --- (d) the observation distinguishes a stall from a runaway -----------------


class _SlowStart(FakeResponseStream):
    """Holds back its first event, as a reasoning model does before it writes."""

    async def __anext__(self):
        if self.consumed == 0:
            await asyncio.sleep(0.12)
        return await super().__anext__()


@pytest.mark.asyncio
async def test_time_to_first_delta_and_visible_output_are_observed():
    response = _response({"required_value": "ok"})

    async def create(**kwargs):
        template = stream_of(response, chunk=4)
        return _SlowStart(list(template._events))

    result = await OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
    ).call_with_tool(_request())
    observation = result.provider_observation
    assert observation["stream_first_delta_ms"] >= 100
    assert observation["stream_first_delta_ms"] <= observation["sdk_await_ms"]
    assert observation["stream_output_chars"] == len(response.output_text)
    assert observation["stream_output_deltas"] == -(-len(response.output_text) // 4)


@pytest.mark.asyncio
async def test_a_stall_has_no_first_delta_and_no_output():
    async def create(**kwargs):
        class _Stall(FakeResponseStream):
            async def __anext__(self):
                await asyncio.sleep(30)

        return _Stall([])

    provider = OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)),
        api_key="test",
        timeout_seconds=1,
    )
    with pytest.raises(TimeoutError) as caught:
        await provider.call_with_tool(_request())
    observation = caught.value.provider_observation
    assert observation["stream_first_delta_ms"] is None
    assert observation["stream_output_chars"] == 0
    assert observation["stream_end"] == "none"


def test_the_sanitizer_keeps_only_well_formed_stream_fields():
    from app.features.plan_generation.infrastructure.provider_observation import (
        sanitize_observation,
    )

    data = sanitize_observation(
        {
            "version": "provider-observation/1",
            "stream_first_delta_ms": float("nan"),
            "stream_output_chars": True,
            "stream_output_deltas": -1,
            "stream_max_whitespace_run": "1024",
            "stream_end": "partial text here",
        }
    )
    assert data["stream_first_delta_ms"] is None
    assert data["stream_output_chars"] is None
    assert data["stream_output_deltas"] is None
    assert data["stream_max_whitespace_run"] is None
    assert data["stream_end"] is None


# --- classification and ledger --------------------------------------------------


def test_the_degenerate_failure_is_classified_by_its_own_code_everywhere():
    from app.features.plan_generation.application.call_ledger import _classify_exception
    from app.features.plan_generation.application.candidate_recovery import _recoverable
    from app.features.plan_generation.domain.errors import (
        DegenerateOutputError,
        ToolCallMissingError,
    )
    from app.features.plan_generation.jobs.worker import _classify_provider_cause
    from app.features.plan_generation.policy import failure_policy as fp
    from app.services.generation_episode import FAILURE_TRANSIENT, class_for_code

    error = DegenerateOutputError("synthetic")
    assert isinstance(error, ToolCallMissingError)
    assert _recoverable(error) is True
    assert _classify_exception(error) == "degenerate"
    assert len("degenerate") <= 16  # plan_generation_calls.outcome is String(16)
    assert _classify_exception(ToolCallMissingError("x", code="LLM_TRUNCATED")) == "truncated"
    # A code-less one is a malformed answer, not a truncation (C4-5).
    assert _classify_exception(ToolCallMissingError("x")) == "invalid_output"
    assert class_for_code("LLM_DEGENERATE_OUTPUT") == FAILURE_TRANSIENT
    assert fp.outcome_for(fp.FailureKind.DEGENERATE_OUTPUT) == "TECHNICAL_FAILURE"
    chained = RuntimeError("Legs: openai: DegenerateOutputError: synthetic || gemini: x")
    code, message = _classify_provider_cause(chained)
    assert code == "LLM_DEGENERATE_OUTPUT" and "degenerate output" in message


@pytest.mark.asyncio
async def test_a_recorded_degenerate_call_replays_as_the_failure_not_as_an_answer():
    from app.features.plan_generation.domain.errors import DegenerateOutputError
    from app.features.plan_generation.infrastructure.replay_provider import (
        ScriptedLLMProvider,
    )

    provider = ScriptedLLMProvider(
        [
            {
                "stage": "clinical_interpretation",
                "prompt_sha": "*",
                "outcome": "degenerate",
                "error_class": "DegenerateOutputError",
                "response_json": {"degenerate": True, "partial_output_text": "{   "},
            }
        ]
    )
    with pytest.raises(DegenerateOutputError):
        await provider.call_with_tool(_request())
