"""Durable request correlation must not require a vendor telemetry exporter."""

import asyncio
import uuid

import httpx
import pytest
from fastapi import FastAPI

from app.core import telemetry
from app.core.request_context import reset_request_id, set_request_id
from app.features.plan_generation.api.routes import _hash_payload
from app.features.plan_generation.infrastructure.job_repo import _trace_id_from
from app.middleware.request_id import RequestIDMiddleware


def test_exporter_off_still_stamps_durable_trace_and_request_identity(monkeypatch):
    monkeypatch.setattr(telemetry, "_configured", False)
    request_id = str(uuid.uuid4())
    token = set_request_id(request_id)
    original = {"patient_id": 127, "case_history_text": "private case content"}
    try:
        result = telemetry.inject_trace_context(original)
    finally:
        reset_request_id(token)
    assert _trace_id_from(result) is not None
    assert result["__trace_context"]["request_id"] == request_id
    assert "private" not in str(result["__trace_context"])
    assert "__trace_context" not in original
    assert _hash_payload(result) == _hash_payload(original)


@pytest.mark.asyncio
async def test_concurrent_real_request_middleware_keeps_each_header_with_its_job(monkeypatch):
    monkeypatch.setattr(telemetry, "_configured", False)
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)

    @app.post("/enqueue-probe")
    async def enqueue():
        await asyncio.sleep(0)
        return telemetry.inject_trace_context({"patient_id": 127})

    ids = [str(uuid.uuid4()) for _ in range(20)]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        responses = await asyncio.gather(
            *(client.post("/enqueue-probe", headers={"X-Request-ID": rid}) for rid in ids)
        )
    traces = []
    for rid, response in zip(ids, responses):
        assert response.status_code == 200
        assert response.headers["x-request-id"] == rid
        assert response.json()["__trace_context"]["request_id"] == rid
        traces.append(_trace_id_from(response.json()))
    assert None not in traces and len(set(traces)) == len(ids)


def test_untrusted_request_id_text_is_not_copied_into_durable_metadata(monkeypatch):
    monkeypatch.setattr(telemetry, "_configured", False)
    token = set_request_id("Patient medical details in an untrusted header")
    try:
        result = telemetry.inject_trace_context({})
    finally:
        reset_request_id(token)
    assert _trace_id_from(result)
    assert "request_id" not in result["__trace_context"]
    assert "medical" not in str(result["__trace_context"])


def test_propagator_failure_still_creates_local_correlation(monkeypatch):
    from opentelemetry import propagate

    def fail(_carrier):
        raise RuntimeError("optional propagator unavailable")

    monkeypatch.setattr(propagate, "inject", fail)
    result = telemetry.inject_trace_context({})
    assert _trace_id_from(result)
    assert result["__trace_context"]["correlation_source"] == "local"
    assert result["__trace_context"]["traceparent"].endswith("-00")


def test_optional_sdk_missing_still_creates_local_correlation(monkeypatch):
    import builtins

    original_import = builtins.__import__

    def without_otel(name, *args, **kwargs):
        if name.startswith("opentelemetry"):
            raise ImportError("optional SDK not installed")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_otel)
    result = telemetry.inject_trace_context({})
    assert _trace_id_from(result)
    assert result["__trace_context"]["correlation_source"] == "local"


@pytest.mark.parametrize(
    "parent",
    [
        None,
        42,
        "private text",
        "00-" + "0" * 32 + "-" + "1" * 16 + "-01",
        "00-" + "1" * 32 + "-" + "0" * 16 + "-01",
    ],
)
def test_invalid_parent_is_replaced_without_persisting_arbitrary_data(monkeypatch, parent):
    from opentelemetry import propagate

    monkeypatch.setattr(
        propagate,
        "inject",
        lambda carrier: carrier.update(traceparent=parent, baggage="private case"),
    )
    result = telemetry.inject_trace_context({})
    assert _trace_id_from(result)
    assert result["__trace_context"]["correlation_source"] == "local"
    assert "baggage" not in result["__trace_context"]


def test_existing_parent_survives_without_exporter_and_baggage_does_not(monkeypatch):
    from opentelemetry import propagate

    parent = "00-" + "1" * 32 + "-" + "2" * 16 + "-01"
    monkeypatch.setattr(telemetry, "_configured", False)
    monkeypatch.setattr(
        propagate,
        "inject",
        lambda carrier: carrier.update(
            traceparent=parent,
            tracestate="vendor=opaque",
            baggage="private case",
            other="private text",
        ),
    )
    result = telemetry.inject_trace_context({})
    assert result["__trace_context"] == {"traceparent": parent, "tracestate": "vendor=opaque"}
    assert _trace_id_from(result) == "1" * 32
