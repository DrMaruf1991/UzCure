"""Provider-neutral tracing with an in-process privacy boundary.

OTEL_TRACES_EXPORTER=console exports sanitized spans to stdout; none (the
default) disables span export. Structured application logging, numeric metrics
and durable local correlation remain independent. No remote exporter is loaded.
"""

from __future__ import annotations

import logging
import os
import re
import uuid

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Allowlist - the ONLY attributes that may leave the process on our spans.
# Everything else is dropped, including anything an upstream instrumentation
# adds in a future version. Extending this list is a reviewed code change.
# ---------------------------------------------------------------------------
_ATTRIBUTE_ALLOWLIST = frozenset(
    {
        # business correlation (opaque ids, never clinical content)
        "uzcure.generation_id",
        "uzcure.stage",
        "uzcure.language",
        "uzcure.terminal_status",
        "uzcure.error_code",
        "uzcure.attempt",
        "uzcure.release",
        # HTTP shape (no bodies, no query strings - see _sanitize below)
        "http.request.method",
        "http.response.status_code",
        "http.route",
        "url.scheme",
        "server.address",
        "network.protocol.version",
        # legacy semconv spellings still emitted by some instrumentations
        "http.method",
        "http.status_code",
        "http.route",
        "http.scheme",
        "http.flavor",
        "http.host",
        # generic span bookkeeping
        "otel.status_code",
        "exception.type",  # class name only; message/stack are stripped below
        "thread.id",
    }
)

# exception.message / exception.stacktrace may embed request context or
# clinical strings; the type name alone is enough to correlate with the
# encrypted forensics that live in PostgreSQL.
_EVENT_ATTRIBUTE_ALLOWLIST = frozenset({"exception.type"})


def _install_sanitizer_methods():
    """Build the allowlist SpanProcessor lazily so importing this module never
    requires opentelemetry to be installed (tests, tooling, cold scripts)."""
    from opentelemetry.sdk.trace import SpanProcessor

    class AllowlistSpanProcessor(SpanProcessor):
        """Drop every span attribute not explicitly allowlisted (section 7 privacy).

        Runs on_end before the console export processor. All free-text channels
        are bounded in-process before serialization.
        """

        def on_end(self, span) -> None:  # type: ignore[override]
            from opentelemetry.sdk.trace import Event
            from opentelemetry.trace import Link, SpanContext, Status, TraceFlags, TraceState

            try:
                span._context = sanitize_trace_context(span.context)
                attrs = dict(getattr(span, "attributes", None) or {})
                span._attributes = sanitize_attributes(attrs)
                # Span/event names and Status.description are independent free
                # text channels, not attributes. Keep bounded operation names
                # and error status; details belong in protected diagnostics.
                if span.name not in {"rehab.generation", "api.request"}:
                    span._name = (
                        "http.request"
                        if "http.request.method" in attrs or "http.method" in attrs
                        else "application.operation"
                    )
                span._status = Status(span.status.status_code)
                span._links = tuple(Link(sanitize_trace_context(link.context), attributes={}) for link in (span.links or ()))
                span._events = tuple(
                    Event(
                        name="exception" if event.name == "exception" else "telemetry.event",
                        timestamp=event.timestamp,
                        attributes={
                            key: value for key, value in (event.attributes or {}).items()
                            if key in _EVENT_ATTRIBUTE_ALLOWLIST
                        },
                    )
                    for event in (span.events or ())
                )
            except Exception:  # SDK incompatibility must not export raw context.
                logger.error("telemetry sanitization failed; discarding span payload")
                span._context = SpanContext(0, 0, False, TraceFlags(0), TraceState())
                span._name = "telemetry.sanitization_failure"
                span._attributes = {}
                span._events = ()
                span._links = ()
                span._status = Status()

    return AllowlistSpanProcessor


def sanitize_trace_context(context):
    """Export only bounded W3C identity; vendor TraceState stays local.

    Rebuild instead of mutating the caller context. Span and link exporters use
    this same owner, preserving numeric identity, sampling flags and remoteness.
    """
    from opentelemetry.trace import SpanContext, TraceState
    return SpanContext(
        trace_id=context.trace_id, span_id=context.span_id,
        is_remote=context.is_remote, trace_flags=context.trace_flags,
        trace_state=TraceState(),
    )


def sanitize_attributes(attrs: dict) -> dict:
    """Pure allowlist filter - exists so tests can assert the boundary without
    an OTel SDK or an exporter."""
    return {k: v for k, v in attrs.items() if k in _ATTRIBUTE_ALLOWLIST}


_configured = False
_provider = None


def _service_name() -> str:
    value = (os.environ.get("OTEL_SERVICE_NAME") or "").strip()
    return value if re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]{0,63}", value) else "myrehab-api"


def _console_exporter():
    from opentelemetry.sdk.trace.export import ConsoleSpanExporter
    return ConsoleSpanExporter()


def init_telemetry() -> bool:
    """Initialize before FastAPI. Return true only for an installed exporter.

    Resource() deliberately avoids SDK environment/resource detectors: arbitrary
    OTEL_RESOURCE_ATTRIBUTES must not introduce another free-text export channel.
    """
    global _configured, _provider
    if _configured:
        return True
    mode = (os.environ.get("OTEL_TRACES_EXPORTER") or "none").strip().lower()
    if mode == "none":
        logger.info("span export disabled; structured logging and local correlation remain active")
        return False
    if mode != "console":
        logger.error("unsupported span exporter; only console or none is permitted")
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from app.core.config_contract import service_name_for_slot, slot_name

        instance = (os.environ.get("UZCURE_INSTANCE_ID") or "").strip()
        instance = instance if re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", instance) else slot_name()
        release = os.environ.get("GIT_COMMIT_SHA", "")
        release = release[:12] if re.fullmatch(r"[0-9a-f]{7,40}", release) else "unknown"
        provider = TracerProvider(resource=Resource({
            "service.name": service_name_for_slot(_service_name()),
            "service.version": release,
            "service.instance.id": instance,
            "deployment.environment": slot_name(),
        }))
        provider.add_span_processor(_install_sanitizer_methods()())
        provider.add_span_processor(SimpleSpanProcessor(_console_exporter()))
        _provider = provider
        trace.set_tracer_provider(provider)
        if trace.get_tracer_provider() is not provider:
            provider.shutdown()
            _provider = None
            logger.error("span export unavailable: an existing provider owns tracing")
            return False
        _configured = True
        logger.info("sanitized console span export enabled")
        return True
    except Exception:  # Observability must never fail a clinical request.
        logger.error("span export initialization failed; structured logging remains active")
        return False


def instrument_application(app) -> None:
    if not _configured:
        return
    try:
        # The website owns correlation outside ServerErrorMiddleware. Its
        # supported ASGI boundary must receive our sanitized provider directly;
        # FastAPIInstrumentor rewrites internals assuming a different stack.
        custom_boundary = getattr(app, "instrument_requests", None)
        if callable(custom_boundary):
            custom_boundary(tracer_provider=_provider)
        else:
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
            FastAPIInstrumentor.instrument_app(app, tracer_provider=_provider)
    except Exception:
        logger.error("request tracing unavailable; structured logging remains active")


def inject_trace_context(payload: dict) -> dict:
    """Persist correlation even when the optional telemetry exporter is off.

    Keep an existing valid W3C parent. Without one, allocate an unsampled
    local context: this is durable correlation, not proof of an exported span.
    Only opaque transport identifiers enter the carrier; it is excluded from
    idempotency hashing and removed before clinical command validation.
    """
    injected: dict = {}
    try:
        from opentelemetry.propagate import inject

        inject(injected)
    except Exception:  # noqa: BLE001 - exporter/SDK failure cannot lose correlation
        pass
    parent = injected.get("traceparent", "")
    valid_parent = isinstance(parent, str) and re.fullmatch(
        r"00-(?!0{32}-)[0-9a-f]{32}-(?!0{16}-)[0-9a-f]{16}-[0-9a-f]{2}", parent
    )
    if valid_parent:
        carrier = {"traceparent": parent}
        # Validate vendor state instead of persisting arbitrary propagator data
        # (including baggage). Invalid state must not discard the valid parent.
        try:
            from opentelemetry.trace import TraceState

            state = injected.get("tracestate")
            if isinstance(state, str) and len(state) <= 512:
                normalized = TraceState.from_header([state]).to_header()
                if normalized:
                    carrier["tracestate"] = normalized
        except Exception:  # noqa: BLE001 - optional vendor state
            pass
    else:
        carrier = {
            "traceparent": f"00-{uuid.uuid4().hex}-{uuid.uuid4().hex[:16]}-00",
            "correlation_source": "local",
        }
    from app.core.request_context import get_request_id, valid_request_id

    # The HTTP header is client-controlled. Copy only the one bounded identity
    # contract (request_context.valid_request_id), never arbitrary header text,
    # into the durable job payload; a second hand-written copy of that contract
    # here refused the edge's own id form (R22).
    request_id = valid_request_id(get_request_id())
    if request_id:
        carrier["request_id"] = request_id
    return {**payload, "__trace_context": carrier}


def _generation_span(generation_id: str, language: str | None, carrier: dict | None = None):
    """Context manager: one span per generation attempt, carrying ONLY the
    allowlisted business identity. Safe no-op when telemetry is off."""
    import contextlib

    @contextlib.contextmanager
    def _noop():
        yield None

    if not _configured:
        return _noop()
    try:
        from opentelemetry import trace

        tracer = trace.get_tracer("uzcure.plan_generation")
        _ctx = None
        if carrier:
            try:
                from opentelemetry.propagate import extract

                _ctx = extract(carrier)
            except Exception:  # noqa: BLE001
                _ctx = None
        span_cm = tracer.start_as_current_span("rehab.generation", context=_ctx)

        @contextlib.contextmanager
        def _wrapped():
            with span_cm as span:
                try:
                    span.set_attribute("uzcure.generation_id", str(generation_id))
                    if language:
                        span.set_attribute("uzcure.language", str(language))
                except Exception:  # noqa: BLE001
                    pass
                yield span

        return _wrapped()
    except Exception:  # noqa: BLE001
        return _noop()


def generation_span(generation_id: str, language: str | None = None, *, carrier: dict | None = None):
    """Restore existing durable identity for logs independently of exporters."""
    import contextlib
    import re
    from app.core.request_context import (
        valid_request_id, set_request_id, reset_request_id,
        set_generation_context, reset_generation_context,
    )
    @contextlib.contextmanager
    def correlated():
        data = carrier if isinstance(carrier, dict) else {}
        parent = data.get("traceparent", "")
        match = re.fullmatch(r"00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}", parent) if isinstance(parent, str) else None
        trace_id = match[1] if match and match[2] != "0" * 16 else ""
        rid_token = set_request_id(valid_request_id(data.get("request_id", "")))
        generation_token = set_generation_context(str(generation_id), trace_id)
        try:
            with _generation_span(generation_id, language, carrier=carrier) as span:
                yield span
        finally:
            reset_generation_context(generation_token)
            reset_request_id(rid_token)
    return correlated()
