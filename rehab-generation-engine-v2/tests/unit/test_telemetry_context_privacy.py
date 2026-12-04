"""Actual console serialization must not export free-text W3C vendor state."""
import io
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
from opentelemetry.trace import Link, NonRecordingSpan, SpanContext, TraceFlags, TraceState
from app.core.telemetry import _install_sanitizer_methods


def test_console_strips_primary_and_link_vendor_state_without_losing_identity():
    output = io.StringIO()
    finished = []
    class RecordingConsoleExporter(ConsoleSpanExporter):
        def export(self, spans):
            finished.extend(spans)
            return super().export(spans)
    provider = TracerProvider(resource=Resource({"service.name": "privacy-test"}))
    provider.add_span_processor(_install_sanitizer_methods()())
    provider.add_span_processor(SimpleSpanProcessor(RecordingConsoleExporter(out=output)))
    parent = SpanContext(101, 102, True, TraceFlags(1), TraceState([("vendor", "PRIMARY_PRIVATE_SENTINEL")]))
    linked = SpanContext(201, 202, True, TraceFlags(1), TraceState([("vendor", "LINK_PRIVATE_SENTINEL")]))
    context = trace.set_span_in_context(NonRecordingSpan(parent))
    with provider.get_tracer("privacy-test").start_as_current_span("rehab.generation", context=context, links=[Link(linked)]) as span:
        before = span.get_span_context()
    exported_span, = finished
    exported = exported_span.get_span_context()
    provider.shutdown()
    assert not [sentinel for sentinel in ("PRIMARY_PRIVATE_SENTINEL", "LINK_PRIVATE_SENTINEL") if sentinel in output.getvalue()]
    assert (exported.trace_id, exported.span_id, exported.trace_flags, exported.is_remote) == (
        before.trace_id, before.span_id, before.trace_flags, before.is_remote)
    assert exported.trace_id == parent.trace_id
    assert not exported.trace_state
    link, = exported_span.links
    assert (link.context.trace_id, link.context.span_id, link.context.trace_flags, link.context.is_remote) == (
        linked.trace_id, linked.span_id, linked.trace_flags, linked.is_remote)
    assert not link.context.trace_state
    # Export sanitization must not mutate protected caller/parent correlation.
    assert parent.trace_state.get("vendor") == "PRIMARY_PRIVATE_SENTINEL"
    assert linked.trace_state.get("vendor") == "LINK_PRIVATE_SENTINEL"
    assert span.get_span_context().trace_state.get("vendor") == "PRIMARY_PRIVATE_SENTINEL"
