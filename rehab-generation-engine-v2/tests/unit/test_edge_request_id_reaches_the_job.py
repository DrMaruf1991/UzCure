"""R22: one bounded request identifier from the edge through the API to the generation job.

LIVE (staging, 2026-10-09): GET /health/live was logged by the edge as request_id
1ca80d526572b6ebedf383e4d68a5874 and answered by the API as X-Request-ID
0269d7d3-cdf6-480d-972b-591845a70c8e. nginx's `$request_id` is 32 lowercase hex; the
API's identity contract (request_context.valid_request_id, and a second hand copy in
telemetry.inject_trace_context) admitted only the hyphenated UUID, so an edge identifier
was discarded and replaced, and the edge, API and job logs never shared one id.

The contract is one function: the hyphenated UUID or the 32-hex form, nothing else
(bounded, no free text). The API keeps it, the job carrier persists it, the worker restores
it, and every structured log line carries it.
"""
import pytest

from app.core import telemetry
from app.core.request_context import (
    get_request_id,
    reset_request_id,
    set_request_id,
    valid_request_id,
)

EDGE = "1ca80d526572b6ebedf383e4d68a5874"  # nginx $request_id shape (live staging edge log)
UUID = "0269d7d3-cdf6-480d-972b-591845a70c8e"


@pytest.mark.parametrize("value", [EDGE, UUID, EDGE.upper()])
def test_the_edge_and_uuid_forms_are_one_contract(value):
    assert valid_request_id(value) == value


@pytest.mark.parametrize(
    "value",
    ["", "abc", EDGE + "0", EDGE[:-1], EDGE[:-1] + "g", UUID + "x", " " + EDGE, EDGE + "\n",
     "1ca80d52-6572-b6eb-edf3-83e4d68a5874-00", "x" * 4096, "../../etc/passwd", "a;DROP TABLE x", None, 7],
)
def test_malformed_identifiers_are_refused(value):
    assert valid_request_id(value) == ""


@pytest.mark.parametrize("value", [EDGE, UUID])
def test_the_api_identifier_rides_the_job_carrier_into_the_worker(value):
    token = set_request_id(value)
    try:
        payload = telemetry.inject_trace_context({"case": "synthetic"})
    finally:
        reset_request_id(token)
    carrier = payload["__trace_context"]
    assert carrier["request_id"] == value

    # The worker restores it for every log line of the attempt (the host's
    # JSONFormatter reads get_request_id(); asserted in the host suite).
    with telemetry.generation_span("0" * 31 + "1", "en", carrier=carrier):
        assert get_request_id() == value
    assert get_request_id() == ""


def test_a_malformed_identifier_never_enters_the_job_carrier():
    token = set_request_id("free text\nINJECTED")
    try:
        carrier = telemetry.inject_trace_context({})["__trace_context"]
    finally:
        reset_request_id(token)
    assert "request_id" not in carrier
