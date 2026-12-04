"""Real SDK/ASGI proof for the shared owner and the website error boundary."""
import io
import json
import os
import subprocess
import sys
from pathlib import Path
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from app.core import telemetry
from app.core.request_context import get_request_id
from app.core.website_application import CorrelatedFastAPI


@pytest.mark.parametrize("application", [CorrelatedFastAPI, FastAPI])
@pytest.mark.parametrize("path, status", [("/ok", 200), ("/fail", 500)])
def test_shared_owner_exports_one_sanitized_server_span(application, path, status, monkeypatch):
    output = io.StringIO()
    sink = InMemorySpanExporter()
    provider = TracerProvider(resource=Resource({"service.name": "request-boundary-test"}))
    provider.add_span_processor(telemetry._install_sanitizer_methods()())
    provider.add_span_processor(SimpleSpanProcessor(sink))
    provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter(out=output)))
    monkeypatch.setattr(telemetry, "_configured", True)
    monkeypatch.setattr(telemetry, "_provider", provider)
    app = application()
    @app.get("/ok")
    def ok():
        return {"request_id": get_request_id(), "carrier": telemetry.inject_trace_context({})}
    @app.get("/fail")
    def fail():
        raise RuntimeError("PRIVATE_500_EXCEPTION_SENTINEL")
    telemetry.instrument_application(app)
    # Reproduce the extra no-provider setup only while it remains in host main.
    source = (Path(__file__).resolve().parents[2] / "app/main.py").read_text(encoding="utf-8")
    if application is CorrelatedFastAPI and "    app.instrument_requests()" in source:
        app.instrument_requests()
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(path, headers={"X-Request-ID": "aac9e2ae-9bce-42c2-a6f1-c95e27df8d41"})
    assert response.status_code == status
    spans = [span for span in sink.get_finished_spans() if span.kind == SpanKind.SERVER]
    assert len(spans) == 1
    span, = spans
    assert span.attributes.get("http.status_code", span.attributes.get("http.response.status_code")) == status
    assert "PRIVATE_500_EXCEPTION_SENTINEL" not in output.getvalue()
    assert all(event.attributes.get("exception.message") is None for event in span.events)
    assert span.status.description is None
    if application is CorrelatedFastAPI:
        assert response.headers["X-Request-ID"] == "aac9e2ae-9bce-42c2-a6f1-c95e27df8d41"
        if path == "/ok":
            assert response.json()["request_id"] == response.headers["X-Request-ID"]
            assert format(span.context.trace_id, "032x") in response.json()["carrier"]["__trace_context"]["traceparent"]
    provider.shutdown()


def test_host_has_one_request_instrumentation_owner():
    source = (Path(__file__).resolve().parents[2] / "app/main.py").read_text(encoding="utf-8")
    assert source.count("_instrument_application(app)") == 1
    assert "app.instrument_requests()" not in source


@pytest.mark.parametrize("application", ["CorrelatedFastAPI", "FastAPI"])
@pytest.mark.parametrize("mode", ["console", "none"])
def test_real_initialization_and_request_boundary_in_fresh_process(application, mode):
    # A fresh process uses the real SDK global provider registry exactly once.
    # No provider registration mock can conceal incompatible middleware here.
    script = r'''
import io, json, os
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from app.core import telemetry
from app.core.website_application import CorrelatedFastAPI
from app.core.request_context import get_request_id
output = io.StringIO()
telemetry._console_exporter = lambda: ConsoleSpanExporter(out=output)
enabled = telemetry.init_telemetry()
assert enabled == (os.environ['OTEL_TRACES_EXPORTER'] == 'console')
sink = InMemorySpanExporter()
if enabled:
    telemetry._provider.add_span_processor(SimpleSpanProcessor(sink))
application = CorrelatedFastAPI if os.environ['BOUNDARY_TEST_APP'] == 'CorrelatedFastAPI' else FastAPI
app = application()
@app.get('/ok')
def ok():
    return {'request_id': get_request_id(), 'carrier': telemetry.inject_trace_context({})}
@app.get('/fail')
def fail():
    raise RuntimeError('PRIVATE_REQUEST_EXCEPTION_SENTINEL')
telemetry.instrument_application(app)
rid = 'aac9e2ae-9bce-42c2-a6f1-c95e27df8d41'
with TestClient(app, raise_server_exceptions=False) as client:
    success = client.get('/ok', headers={'X-Request-ID': rid})
    error = client.get('/fail', headers={'X-Request-ID': rid})
assert success.status_code == 200
assert error.status_code == 500
spans = [span for span in sink.get_finished_spans() if span.kind == SpanKind.SERVER]
assert len(spans) == (2 if enabled else 0)
assert 'PRIVATE_REQUEST_EXCEPTION_SENTINEL' not in output.getvalue()
if application is CorrelatedFastAPI:
    assert success.headers['X-Request-ID'] == error.headers['X-Request-ID'] == rid
    assert success.json()['request_id'] == rid
    carrier = success.json()['carrier']['__trace_context']
    assert carrier['request_id'] == rid
    if enabled:
        assert any(format(span.context.trace_id, '032x') in carrier['traceparent'] for span in spans)
    else:
        assert carrier['correlation_source'] == 'local'
if enabled:
    telemetry._provider.shutdown()
print(json.dumps({'enabled': enabled, 'server_spans': len(spans), 'success': success.status_code, 'error': error.status_code}))
'''
    result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[2],
                            env={**os.environ, "OTEL_TRACES_EXPORTER": mode,
                                 "BOUNDARY_TEST_APP": application, "MYREHAB_ENV_FILE": ""},
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    proof = json.loads(result.stdout)
    assert proof == {"enabled": mode == "console", "server_spans": 2 if mode == "console" else 0,
                     "success": 200, "error": 500}
