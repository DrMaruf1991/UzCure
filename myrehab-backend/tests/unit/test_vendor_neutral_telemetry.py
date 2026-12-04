"""Console telemetry is real export, sanitized before it reaches stdout."""
import io
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry import trace
from app.core import telemetry


def test_console_initialization_exports_only_sanitized_data(monkeypatch):
    stream = io.StringIO()
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "console")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "myrehab-test")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "patient.note=PRIVATE_RESOURCE_SENTINEL")
    monkeypatch.setattr(telemetry, "_configured", False)
    monkeypatch.setattr(trace, "set_tracer_provider", lambda provider: None)
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: telemetry._provider)
    monkeypatch.setattr(telemetry, "_console_exporter", lambda: ConsoleSpanExporter(out=stream))
    assert telemetry.init_telemetry() is True
    provider = telemetry._provider
    with provider.get_tracer("privacy-test").start_as_current_span("PRIVATE_NAME_SENTINEL") as span:
        span.set_attribute("patient.note", "PRIVATE_ATTRIBUTE_SENTINEL")
        span.set_attribute("uzcure.stage", "author")
        span.add_event("PRIVATE_EVENT_SENTINEL", {"exception.message": "PRIVATE_MESSAGE_SENTINEL"})
    assert "PRIVATE_" not in stream.getvalue()
    assert '"uzcure.stage": "author"' in stream.getvalue()
    assert "myrehab-test" in stream.getvalue()
    provider.shutdown()


def test_none_means_no_export_with_local_correlation(monkeypatch):
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "none")
    monkeypatch.setattr(telemetry, "_configured", False)
    assert telemetry.init_telemetry() is False
    carrier = telemetry.inject_trace_context({})["__trace_context"]
    assert carrier["traceparent"]
    assert not telemetry._configured


def test_unsupported_exporter_is_refused_without_startup_failure(monkeypatch):
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "unsupported-network-exporter")
    monkeypatch.setattr(telemetry, "_configured", False)
    assert telemetry.init_telemetry() is False


def test_no_provider_sdk_or_cloud_identity_in_runtime_sources():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    source = (root / "app/core/telemetry.py").read_text(encoding="utf-8")
    assert "configure_azure_monitor" not in source
    assert "APPLICATIONINSIGHTS" not in source
    requirements = (root / "requirements.txt").read_text(encoding="utf-8")
    assert "azure-monitor" not in requirements
    assert "opentelemetry-sdk==1.43.0" in requirements


def test_initialization_failure_never_discloses_exception_text(monkeypatch, caplog):
    monkeypatch.setattr(telemetry, "_configured", False)
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "console")
    def fail():
        raise RuntimeError("PRIVATE_EXPORTER_ERROR_SENTINEL")
    monkeypatch.setattr(telemetry, "_console_exporter", fail)
    assert telemetry.init_telemetry() is False
    assert "PRIVATE_EXPORTER_ERROR_SENTINEL" not in caplog.text


def test_initialization_is_idempotent(monkeypatch):
    monkeypatch.setattr(telemetry, "_configured", True)
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "unsupported")
    assert telemetry.init_telemetry() is True


def test_request_instrumentation_uses_the_sanitized_provider(monkeypatch):
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    app = object()
    provider = object()
    calls = []
    monkeypatch.setattr(telemetry, "_configured", True)
    monkeypatch.setattr(telemetry, "_provider", provider)
    monkeypatch.setattr(FastAPIInstrumentor, "instrument_app", lambda app, **kw: calls.append((app, kw)))
    telemetry.instrument_application(app)
    assert calls == [(app, {"tracer_provider": provider})]


def test_custom_asgi_boundary_receives_the_sanitized_provider(monkeypatch):
    calls = []
    class CustomBoundary:
        def instrument_requests(self, **kwargs):
            calls.append(kwargs)
    provider = object()
    monkeypatch.setattr(telemetry, "_configured", True)
    monkeypatch.setattr(telemetry, "_provider", provider)
    telemetry.instrument_application(CustomBoundary())
    assert calls == [{"tracer_provider": provider}]
