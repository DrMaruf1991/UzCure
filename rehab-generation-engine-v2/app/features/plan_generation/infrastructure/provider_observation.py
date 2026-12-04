"""Allowlisted, per-call technical observation; never part of a clinical artifact.

SDK await includes client serialization, connection waits, provider processing,
and consumption of the whole streamed response. It is not model or network-only
time. The stream fields say what happened INSIDE that interval: when the first
visible output arrived (a stall never gets one), how much visible output came
before the call ended (a runaway has a lot), and how the stream ended. Counts
and lengths only; no text is ever copied here.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from typing import Any

from contextvars import ContextVar
from typing import Callable

import anthropic
import openai

VERSION = "provider-observation/1"

# Who must hear that a provider accepted a streamed request, and its id, the
# moment it happens (register RC-2). The recording leaf (call_recorder) sets it
# around each physical call so the id reaches the reserved call row at stream
# open, not only at finalisation, which a hard kill never reaches. Called
# synchronously from stream_opened; the listener must not block the loop.
stream_open_listener: ContextVar[Callable[[str | None, str], None] | None] = ContextVar(
    "plan_generation_stream_open_listener", default=None
)
_TIERS = frozenset({"auto", "default", "flex", "scale", "priority", "fast"})
_ID = re.compile(r"[A-Za-z0-9_-]{1,256}\Z")
_TIMES = ("preparation_ms", "sdk_await_ms", "postprocess_ms", "adapter_observation_ms")
_STREAM_COUNTS = ("stream_output_chars", "stream_output_deltas", "stream_max_whitespace_run")
_STREAM_ENDS = frozenset({"completed", "incomplete", "failed", "error", "degenerate_abort", "none"})


def _tier(value: Any) -> tuple[str | None, str]:
    if value is None:
        return None, "missing"
    if isinstance(value, str) and value in _TIERS:
        return value, "reported"
    return None, "unrecognized"


def _request_id(value: Any) -> tuple[str | None, str]:
    if value is None:
        return None, "missing"
    if isinstance(value, str) and _ID.fullmatch(value):
        return value, "reported"
    return None, "invalid"


def sanitize_observation(value: Any) -> dict[str, Any] | None:
    """Copy only defined fields; optional malformed telemetry cannot affect work."""
    if not isinstance(value, dict) or value.get("version") != VERSION:
        return None
    result: dict[str, Any] = {"version": VERSION}
    requested = value.get("requested_service_tier_state")
    result["requested_service_tier_state"] = (
        requested if isinstance(requested, str) and requested in {"omitted", "explicit"} else None
    )
    result["requested_service_tier"] = (
        _tier(value.get("requested_service_tier"))[0] if requested == "explicit" else None
    )
    for field, normalizer, allowed in (
        ("returned_service_tier", _tier, {"reported", "missing", "unrecognized"}),
        ("provider_request_id", _request_id, {"reported", "missing", "invalid"}),
    ):
        normalized, state = normalizer(value.get(field))
        result[field] = normalized
        prior = value.get(field + "_state")
        result[field + "_state"] = (
            prior
            if normalized is None and isinstance(prior, str) and prior in allowed - {"reported"}
            else state
        )
    status = value.get("sdk_status")
    result["sdk_status"] = (
        status
        if isinstance(status, str) and status in {"not_entered", "returned", "raised", "cancelled"}
        else None
    )
    for field in _TIMES:
        number = value.get(field)
        result[field] = (
            round(number, 3)
            if type(number) in (int, float) and math.isfinite(number) and number >= 0
            else None
        )
    written = value.get("cache_write_tokens")
    result["cache_write_tokens"] = written if type(written) is int and written >= 0 else None
    # The reasoning-inclusive `max_output_tokens` actually sent (the wire cap),
    # as distinct from the visible need the request stated. The call row's
    # `max_output_tokens` column records this one; `request_json` keeps the need.
    cap = value.get("wire_max_output_tokens")
    result["wire_max_output_tokens"] = cap if type(cap) is int and cap > 0 else None
    # Time from SDK entry to the first visible output delta. None when no
    # visible output arrived at all: the signature of a stall, as opposed to a
    # runaway, which reaches it and then keeps going.
    first = value.get("stream_first_delta_ms")
    result["stream_first_delta_ms"] = (
        round(first, 3)
        if type(first) in (int, float) and math.isfinite(first) and first >= 0
        else None
    )
    for field in _STREAM_COUNTS:
        number = value.get(field)
        result[field] = number if type(number) is int and number >= 0 else None
    end = value.get("stream_end")
    result["stream_end"] = end if isinstance(end, str) and end in _STREAM_ENDS else None
    # Why this call was sent at the Standard or the Fast tier
    # (application/service_tier_policy.py): the projection the price rests on.
    decision = value.get("service_tier_decision")
    result["service_tier_decision"] = _tier_decision(decision)
    # How the contract was enforced on this call (anthropic_provider): on the
    # wire by the grammar, or in the prompt with the answer graded locally.
    mode = value.get("output_mode")
    result["output_mode"] = mode if isinstance(mode, str) and mode in _OUTPUT_MODES else None
    grade = value.get("contract_grade")
    result["contract_grade"] = grade if isinstance(grade, str) and grade in {"conforming"} else None
    result["provider_error"] = _provider_error(value.get("provider_error"))
    # The grammar refusal (an unbilled 400) this call answered by its one schema-guided dispatch.
    result["grammar_refused_request_id"] = _request_id(value.get("grammar_refused_request_id"))[0]
    return result


_OUTPUT_MODES = {"strict_grammar", "schema_guided_json"}


def _error_kind(error: BaseException) -> str | None:
    """The vendor's structured error kind (`invalid_request_error`, ...), never its free text:
    the observation carries no content, and an error message can echo the request."""
    body = getattr(error, "body", None)
    if isinstance(body, dict):
        inner = body.get("error")
        if isinstance(inner, dict) and isinstance(inner.get("type"), str):
            return inner["type"]
    return None


_ERROR_KIND = re.compile(r"^[a-z_]{1,60}$")


def _provider_error(value: Any) -> dict[str, Any] | None:
    """The vendor's error class, HTTP status and structured kind; None when there was none."""
    if not isinstance(value, dict) or not isinstance(value.get("type"), str) or not value["type"]:
        return None
    status = value.get("status")
    kind = value.get("kind")
    return {
        "type": value["type"][:60],
        "status": status if type(status) is int and 100 <= status <= 599 else None,
        "kind": kind if isinstance(kind, str) and _ERROR_KIND.match(kind) else None,
    }


_TIER_DECISION_NUMBERS = ("projected_standard_s", "remaining_s", "reserve_after_s")


def _tier_decision(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict) or value.get("tier") not in {"standard", "fast"}:
        return None
    out: dict[str, Any] = {"tier": value["tier"]}
    for field in _TIER_DECISION_NUMBERS:
        number = value.get(field)
        out[field] = (
            round(float(number), 1)
            if type(number) in (int, float) and math.isfinite(number)
            else None
        )
    reason = value.get("reason")
    out["reason"] = reason[:80] if isinstance(reason, str) else None
    return out


def _optional_attribute(value: Any, name: str) -> Any:
    try:
        return getattr(value, name, None)
    except Exception:
        return None


class ProviderObservation:
    """A separate instance per invocation; captures no request/response content."""

    def __init__(self) -> None:
        self.start = time.monotonic()
        self.entered: float | None = None
        self.finished: float | None = None
        self.data: dict[str, Any] = {"version": VERSION, "sdk_status": "not_entered"}

    def enter(self, kwargs: dict[str, Any]) -> None:
        self.data["requested_service_tier_state"] = (
            "explicit" if "service_tier" in kwargs else "omitted"
        )
        self.data["requested_service_tier"] = kwargs.get("service_tier")
        # Responses names the reasoning-inclusive ceiling max_output_tokens,
        # Anthropic Messages max_tokens (thinking included there too).
        self.data["wire_max_output_tokens"] = kwargs.get(
            "max_output_tokens", kwargs.get("max_tokens")
        )
        self.entered = time.monotonic()

    def stream_opened(self, request_id: Any) -> None:
        """The provider accepted the streamed request; its id is known from now."""
        self.data["provider_request_id"], self.data["provider_request_id_state"] = _request_id(
            request_id
        )
        listener = stream_open_listener.get()
        if listener is not None:
            try:
                listener(self.data["provider_request_id"], self.data["provider_request_id_state"])
            except Exception:  # noqa: BLE001 - telemetry never interrupts a paid call
                pass
        self.data.setdefault("stream_output_chars", 0)
        self.data.setdefault("stream_output_deltas", 0)
        self.data.setdefault("stream_max_whitespace_run", 0)
        self.data.setdefault("stream_end", "none")

    def stream_delta(self, chars: int, whitespace_run: int) -> None:
        """One visible output delta: counts and the current whitespace run only."""
        if self.data.get("stream_first_delta_ms") is None and self.entered is not None:
            self.data["stream_first_delta_ms"] = (time.monotonic() - self.entered) * 1000
        self.data["stream_output_chars"] = int(self.data.get("stream_output_chars") or 0) + chars
        self.data["stream_output_deltas"] = int(self.data.get("stream_output_deltas") or 0) + 1
        if whitespace_run > int(self.data.get("stream_max_whitespace_run") or 0):
            self.data["stream_max_whitespace_run"] = whitespace_run

    def stream_ended(self, how: str) -> None:
        self.data["stream_end"] = how

    def returned(self, response: Any) -> None:
        self.finished = time.monotonic()
        self.data["sdk_status"] = "returned"
        # A refusal answered by this call's one schema-guided dispatch is not its error.
        self.data["provider_error"] = None
        usage = _optional_attribute(response, "usage")
        details = _optional_attribute(usage, "input_tokens_details")
        written = _optional_attribute(details, "cache_write_tokens")
        if written is None:
            # Anthropic: the accumulated message (anthropic_provider._Message)
            # carries the reported cache writes as cache_creation_input_tokens.
            written = _optional_attribute(response, "cache_creation_input_tokens")
        self.data["cache_write_tokens"] = written
        self.data["returned_service_tier"], self.data["returned_service_tier_state"] = _tier(
            _optional_attribute(response, "service_tier")
        )
        self._learn_request_id(_optional_attribute(response, "_request_id"))

    def raised(self, error: BaseException) -> None:
        self.finished = time.monotonic()
        self.data["sdk_status"] = (
            "cancelled" if isinstance(error, asyncio.CancelledError) else "raised"
        )
        if isinstance(error, (openai.APIStatusError, anthropic.APIStatusError)):
            self._learn_request_id(error.request_id)
            # The vendor's own words for a rejected request (staging 2026-10-17: two
            # verify 400s whose "Schema is too complex." was recorded nowhere).
            self.data["provider_error"] = _provider_error({
                "type": type(error).__name__,
                "status": getattr(error, "status_code", None),
                "kind": _error_kind(error),
            })

    def _learn_request_id(self, value: Any) -> None:
        """A later event's id replaces the known one only when it is itself an id.

        UA-11, AGENT-E E-10: a status error with no x-request-id header and a
        returned Response with a malformed `_request_id` each overwrote the id
        learned when the stream opened with None, the one key that reconciles a
        possibly billed call against the vendor's records. With no id known
        yet, the later event's state (missing, invalid) is recorded as before.
        """
        normalized, state = _request_id(value)
        if normalized is None and self.data.get("provider_request_id") is not None:
            return
        self.data["provider_request_id"], self.data["provider_request_id_state"] = (
            normalized,
            state,
        )

    def finish(self) -> dict[str, Any]:
        end = time.monotonic()
        self.data.update(
            preparation_ms=((self.entered if self.entered is not None else end) - self.start)
            * 1000,
            sdk_await_ms=(self.finished - self.entered) * 1000
            if self.entered is not None and self.finished is not None
            else None,
            postprocess_ms=(end - self.finished) * 1000
            if self.data["sdk_status"] == "returned" and self.finished is not None
            else None,
            adapter_observation_ms=(end - self.start) * 1000,
        )
        return sanitize_observation(self.data) or {"version": VERSION}
