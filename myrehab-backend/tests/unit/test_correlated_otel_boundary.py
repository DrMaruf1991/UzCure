"""Real OTel SDK spans and request IDs across normal and unhandled-error responses."""
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from app.core.website_application import CorrelatedFastAPI
from app.core.request_context import get_request_id
from app.core.telemetry import inject_trace_context

@pytest.mark.parametrize('path,expected', [('/ok',200),('/fail',500)])
def test_server_span_and_correlation_survive_framework_error_boundary(path,expected):
    exporter=InMemorySpanExporter(); provider=TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    app=CorrelatedFastAPI()
    @app.get('/ok')
    def ok(): return {'request_id':get_request_id(),'carrier':inject_trace_context({})}
    @app.get('/fail')
    def fail(): raise RuntimeError('synthetic error')
    if hasattr(app,'instrument_requests'):
        app.instrument_requests(tracer_provider=provider)
    else:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        FastAPIInstrumentor.instrument_app(app,tracer_provider=provider)
    with TestClient(app,raise_server_exceptions=False) as client:
        response=client.get(path,headers={'X-Request-ID':'aac9e2ae-9bce-42c2-a6f1-c95e27df8d41'})
    assert response.status_code==expected
    assert response.headers['X-Request-ID']=='aac9e2ae-9bce-42c2-a6f1-c95e27df8d41'
    spans=[s for s in exporter.get_finished_spans() if s.kind==SpanKind.SERVER]
    assert len(spans)==1
    assert spans[0].attributes.get('http.status_code',spans[0].attributes.get('http.response.status_code'))==expected
    if path=='/ok':
        assert response.json()['request_id']==response.headers['X-Request-ID']
        carrier=response.json()['carrier']['__trace_context']
        assert format(spans[0].context.trace_id,'032x') in carrier['traceparent']
    provider.shutdown()
