"""v1.1 §5 — the durable record must carry the technical execution identity.

v1.1 keeps TWO identities side by side:

    generation_id = durable business identity
    trace_id      = distributed technical execution identity

and §16 step 2 of the root-cause protocol is literally "CAPTURE generation_id +
trace_id". The audit's correlation chain -- BUILD SHA -> CLINIC -> DOCTOR ->
PATIENT -> EPISODE -> REQUEST ID -> JOB ID -> WORKER/ATTEMPT -> MODEL CALLS ->
PLAN -> POSTGRES -> FRONTEND -> PATIENT CONSEQUENCE -- cannot be walked without
it.

MEASURED on production Application Insights, 2026-09-02:

  * the trace context IS propagated -- `inject_trace_context` stamps a
    `__trace_context` carrier into the job payload and the worker opens
    `generation_span(job_id, ...)` from it;
  * and over a 24-hour window, across dependencies, requests, traces,
    customEvents and customMetrics, `name has 'rehab'` returned ZERO rows and a
    real job id returned ZERO rows -- while auto-instrumented SQL and HTTP
    spans arrived in their thousands.

So the identity existed in flight and landed nowhere queryable. Rather than
guess at the exporter, this applies v1.1 §2 -- PostgreSQL is business truth --
and puts the technical identity in the durable record, where it can be reached
with a query and survives whatever a vendor SDK does.

It is deliberately NOT exposed on the doctor's job status view: that is operator
telemetry, and this codebase already strips model, provider, tokens and cost
from clinical surfaces.
"""

from __future__ import annotations

import re

import pytest

from app.features.plan_generation.infrastructure.job_repo import _trace_id_from
from app.models.plan_generation_job import PlanGenerationJob

_VALID = "4bf92f3577b34da6a3ce929d0e0e4736"


def _carrier(traceparent: str) -> dict:
    return {"__trace_context": {"traceparent": traceparent}}


def test_the_durable_record_has_somewhere_to_put_it():
    cols = {c.name for c in PlanGenerationJob.__table__.columns}
    assert "trace_id" in cols
    col = PlanGenerationJob.__table__.columns["trace_id"]
    assert col.nullable is True, "existing rows must not be invalidated"
    assert col.index is True, "support looks up by trace as often as by job"


def test_a_real_w3c_traceparent_yields_its_trace_id():
    assert _trace_id_from(_carrier(f"00-{_VALID}-00f067aa0ba902b7-01")) == _VALID


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"__trace_context": {}},
        {"__trace_context": {"traceparent": ""}},
        {"__trace_context": {"traceparent": "garbage"}},
        {"__trace_context": {"traceparent": "00-tooshort-x-01"}},
    ],
)
def test_a_missing_or_malformed_carrier_is_null_not_a_guess(payload):
    assert _trace_id_from(payload) is None


def test_the_w3c_invalid_all_zero_id_is_not_stored():
    """W3C defines an all-zero trace id as invalid. Storing it would look like
    a real trace and send support to an empty query."""
    assert _trace_id_from(_carrier(f"00-{'0' * 32}-00f067aa0ba902b7-00")) is None


def test_a_non_hex_id_is_rejected():
    bad = "NOTHEX9f3577b34da6a3ce929d0e0e47"
    assert len(bad) == 32
    assert _trace_id_from(_carrier(f"00-{bad}-00f067aa0ba902b7-01")) is None


def test_extraction_can_never_block_an_enqueue():
    """A telemetry detail must not stop a clinical generation being accepted."""

    class _Hostile(dict):
        def get(self, *_a, **_k):
            raise RuntimeError("boom")

    assert _trace_id_from(_Hostile()) is None


def test_the_enqueue_path_actually_stores_it():
    import inspect

    from app.features.plan_generation.infrastructure import job_repo

    src = inspect.getsource(job_repo)
    assert "trace_id=_trace_id_from(request_payload)" in src


def test_it_is_not_leaked_onto_the_clinical_view():
    """Operator telemetry stays off the doctor's screen, like model and cost."""
    from app.features.plan_generation.api.schemas import JobStatusResponse

    assert "trace_id" not in JobStatusResponse.model_fields
