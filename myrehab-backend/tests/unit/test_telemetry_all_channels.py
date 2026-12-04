"""Real exporter probes cover telemetry channels beyond span attributes."""
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Status, StatusCode, Link, SpanContext, TraceFlags
from app.core.telemetry import _install_sanitizer_methods

SENTINEL = 'SYNTHETIC_PERSON_OMEGA_PRIVATE_NOTE'


def exported_span():
    sink = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(_install_sanitizer_methods()())
    provider.add_span_processor(SimpleSpanProcessor(sink))
    link = Link(SpanContext(1, 2, False, TraceFlags(1)), attributes={'patient.note': SENTINEL})
    with provider.get_tracer('privacy-regression').start_as_current_span(SENTINEL, links=[link]) as span:
        span.set_attribute('http.response.status_code', 500)
        span.set_attribute('otel.status_description', SENTINEL)
        span.set_attribute('user_agent.original', SENTINEL)
        span.set_status(Status(StatusCode.ERROR, SENTINEL))
        span.add_event(SENTINEL, {'patient.note': SENTINEL, 'exception.type': 'ValueError', 'exception.message': SENTINEL})
    result, = sink.get_finished_spans()
    provider.shutdown()
    return result


def test_event_attributes_use_allowlist_not_exception_denylist():
    event, = exported_span().events
    assert dict(event.attributes) == {'exception.type': 'ValueError'}


def test_free_text_span_event_names_and_error_description_do_not_export():
    span = exported_span()
    assert SENTINEL not in span.name
    assert all(SENTINEL not in event.name for event in span.events)
    assert span.status.description is None
    assert span.status.status_code == StatusCode.ERROR


def test_free_text_attribute_channels_removed_but_status_preserved():
    span = exported_span()
    assert dict(span.attributes) == {'http.response.status_code': 500}


def test_link_attributes_do_not_leak_but_trace_identity_survives():
    span = exported_span()
    link, = span.links
    assert not link.attributes
    assert link.context.trace_id == 1
    assert link.context.span_id == 2
