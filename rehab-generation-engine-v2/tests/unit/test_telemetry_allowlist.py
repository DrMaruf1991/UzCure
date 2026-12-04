"""Telemetry privacy boundary — attribute allowlist (v1.1 architecture, §7).

The governing doc says privacy MUST be allowlist/minimize first, redact second:
a span attribute not on ``_ATTRIBUTE_ALLOWLIST`` never leaves the process.
This suite proves BOTH directions: allowlisted keys survive, and realistic
leak candidates (SQL, URLs, prompts, patient identity, Uzbek Cyrillic clinical
text) are dropped — plus the no-op guarantees when telemetry is unconfigured.
"""

from __future__ import annotations

import pytest

from app.core import telemetry
from app.core.telemetry import (
    _ATTRIBUTE_ALLOWLIST,
    _install_sanitizer_methods,
    _service_name,
    generation_span,
    init_telemetry,
    sanitize_attributes,
)

# Realistic leak candidates that MUST NOT survive sanitization. Each one is a
# channel that has carried free text or identity in a real instrumentation.
_LEAK_CANDIDATES = {
    "db.statement": "SELECT diagnosis FROM patients WHERE full_name = 'Aliya Karimova'",
    "url.full": "https://api.uzcure.uz/patients?name=Aliya+Karimova&dob=1950-01-02",
    "url.query": "name=Aliya+Karimova&dob=1950-01-02",
    "http.request.body": '{"diagnosis": "lumbar radiculopathy", "patient": "Aliya Karimova"}',
    "gen_ai.prompt": "Generate a rehab plan for a 74-year-old with lumbar radiculopathy",
    "gen_ai.completion": "Week 1: pelvic tilts, 3x10 daily; avoid forward flexion",
    "enduser.id": "patient-8842",
    "patient.name": "Aliya Karimova",
    # Uzbek Cyrillic clinical text — the exact content class the boundary exists for.
    "uzcure.note": "Бел умуртқасида радикулопатия, оғриқ даражаси 7/10, машқлар эҳтиёткорлик билан",
}

_ALLOWED_SAMPLE = {
    "uzcure.generation_id": "job-1234",
    "uzcure.language": "uz-cyrl",
    "uzcure.stage": "authoring",
    "http.request.method": "POST",
    "http.response.status_code": 202,
    "exception.type": "TimeoutError",
}


# ── sanitize_attributes: pure allowlist filter ──────────────────────────────


def test_sanitize_drops_every_non_allowlisted_key():
    out = sanitize_attributes({**_ALLOWED_SAMPLE, **_LEAK_CANDIDATES})
    for key in _LEAK_CANDIDATES:
        assert key not in out, f"{key!r} must never leave the process"


def test_sanitize_keeps_every_allowlisted_key_and_value():
    out = sanitize_attributes({**_ALLOWED_SAMPLE, **_LEAK_CANDIDATES})
    assert {k: out[k] for k in _ALLOWED_SAMPLE} == _ALLOWED_SAMPLE


def test_sanitize_drops_leaked_values_not_just_keys():
    out = sanitize_attributes({**_ALLOWED_SAMPLE, **_LEAK_CANDIDATES})
    joined = " ".join(str(v) for v in out.values())
    assert "Aliya Karimova" not in joined
    assert "радикулопатия" not in joined
    assert "SELECT" not in joined


def test_sanitize_of_pure_leak_dict_is_empty():
    assert sanitize_attributes(dict(_LEAK_CANDIDATES)) == {}


# ── the allowlist itself must not admit free-text channels ──────────────────


def test_allowlist_contains_no_free_text_keys():
    forbidden = {
        "db.statement",
        "url.full",
        "url.query",
        "gen_ai.prompt",
        "gen_ai.completion",
        "exception.message",
        "exception.stacktrace",
    }
    leaked = forbidden & _ATTRIBUTE_ALLOWLIST
    assert not leaked, f"free-text keys must never be allowlisted: {sorted(leaked)}"


# ── init_telemetry: inert without a connection string ───────────────────────


def test_telemetry_service_name_uses_mobile_role_setting(monkeypatch):
    monkeypatch.setenv("OTEL_SERVICE_NAME", "myrehab-mobile-api")
    assert _service_name() == "myrehab-mobile-api"


def test_telemetry_service_name_defaults_for_full_backend(monkeypatch):
    monkeypatch.delenv("OTEL_SERVICE_NAME", raising=False)
    assert _service_name() == "myrehab-api"


def test_init_telemetry_is_a_noop_without_exporter(monkeypatch):
    monkeypatch.setattr(telemetry, "_configured", False)
    monkeypatch.delenv("OTEL_TRACES_EXPORTER", raising=False)
    assert init_telemetry() is False
    assert telemetry._configured is False, "must stay inert, not half-configure"


def test_init_telemetry_treats_blank_exporter_as_unset(monkeypatch):
    monkeypatch.setattr(telemetry, "_configured", False)
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "   ")
    assert init_telemetry() is False
    assert telemetry._configured is False


# ── generation_span: safe no-op when telemetry is off ───────────────────────


def test_generation_span_is_usable_and_yields_when_unconfigured(monkeypatch):
    monkeypatch.setattr(telemetry, "_configured", False)
    entered = False
    with generation_span("job-x", "uz-cyrl") as span:
        entered = True
        assert span is None  # no-op path yields no live span
    assert entered


# ── end-to-end: AllowlistSpanProcessor against a real OTel SDK ──────────────


def test_allowlist_span_processor_strips_exported_attributes():
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    AllowlistSpanProcessor = _install_sanitizer_methods()
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    # Sanitizer first: it must mutate attributes before the export processor runs.
    provider.add_span_processor(AllowlistSpanProcessor())
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    tracer = provider.get_tracer("test.uzcure.telemetry")
    with tracer.start_as_current_span("rehab.generation") as span:
        for key, value in {**_ALLOWED_SAMPLE, **_LEAK_CANDIDATES}.items():
            span.set_attribute(key, value)

    (exported,) = exporter.get_finished_spans()
    attrs = dict(exported.attributes)
    assert set(attrs) == set(_ALLOWED_SAMPLE), (
        f"exported span leaked non-allowlisted attributes: "
        f"{sorted(set(attrs) - set(_ALLOWED_SAMPLE))}"
    )
    assert attrs == _ALLOWED_SAMPLE


# ── W3C context through the job carrier (v1.1 addendum) ────────────────────


def test_trace_context_round_trips_through_the_job_payload(monkeypatch):
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    monkeypatch.setattr(telemetry, "_configured", True)
    provider = TracerProvider()
    tracer = provider.get_tracer("t")
    with trace.use_span(tracer.start_span("api.request"), end_on_exit=True) as parent:
        payload = telemetry.inject_trace_context({"case_history_text": "x"})
        assert "__trace_context" in payload, "carrier must be stamped when configured"
        assert "traceparent" in payload["__trace_context"]
        parent_trace = parent.get_span_context().trace_id

    # worker side: the generation span must join the SAME trace
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    wp = TracerProvider()
    wp.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(trace, "get_tracer", lambda name: wp.get_tracer(name))
    with telemetry.generation_span("job-1", "ru", carrier=payload["__trace_context"]):
        pass
    (span,) = exporter.get_finished_spans()
    assert span.context.trace_id == parent_trace, "worker span must join the API trace"


def test_inject_retains_local_correlation_when_unconfigured(monkeypatch):
    monkeypatch.setattr(telemetry, "_configured", False)
    p = {"a": 1}
    result = telemetry.inject_trace_context(p)
    assert result["a"] == 1
    assert result["__trace_context"]["traceparent"]
    assert p == {"a": 1}


def test_trace_carrier_never_reaches_command_validation():
    """GeneratePlanCommand is extra='forbid'; the transport key must be
    stripped by the worker wrapper or every generation fails validation."""
    import inspect
    from app.features.plan_generation.jobs import worker
    from app.features.plan_generation.domain.entities import GeneratePlanCommand
    import pydantic

    src = inspect.getsource(worker._run_job)
    assert 'payload.pop("__trace_context"' in src

    with pytest.raises(pydantic.ValidationError):
        GeneratePlanCommand.model_validate({"__trace_context": {"traceparent": "x"}})


def test_request_hash_is_invariant_under_trace_injection(monkeypatch):
    """CRITICAL regression (adversarial review): a per-request traceparent in
    the payload must never change the idempotency identity hash."""
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    from app.features.plan_generation.api.routes import _hash_payload

    base = {"patient_id": 1, "case_history_text": "x" * 30, "output_language": "ru"}
    h0 = _hash_payload(dict(base))

    monkeypatch.setattr(telemetry, "_configured", True)
    tracer = TracerProvider().get_tracer("t")
    with trace.use_span(tracer.start_span("req1"), end_on_exit=True):
        p1 = telemetry.inject_trace_context(dict(base))
    with trace.use_span(tracer.start_span("req2"), end_on_exit=True):
        p2 = telemetry.inject_trace_context(dict(base))
    assert p1["__trace_context"] != p2["__trace_context"], "distinct traces expected"
    assert _hash_payload(p1) == h0
    assert _hash_payload(p2) == h0
