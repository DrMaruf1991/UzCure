"""R22: both API profiles keep a valid edge request id and refuse a malformed one.

The website profile (correlate_access=True) validated X-Request-ID; the other profile's
`dispatch` path echoed ANY header text into the response, the log context and (through
telemetry) the job carrier attempt. Both paths now share request_context.valid_request_id:
the edge's 32-hex `$request_id` or a hyphenated UUID is kept verbatim, anything else is
replaced by a server-minted UUID. The JSON log line carries the same id.
"""
import json
import logging
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.request_context import get_request_id
from app.core.request_logging import JSONFormatter
from app.middleware.request_id import RequestIDMiddleware

EDGE = "1ca80d526572b6ebedf383e4d68a5874"
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _client(correlate):
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware, correlate_access=correlate)

    @app.get("/probe")
    def probe():
        record = logging.LogRecord("app.api", logging.INFO, __file__, 1, "probe", None, None)
        return {"seen": get_request_id(), "log": json.loads(JSONFormatter().format(record))["request_id"]}

    return TestClient(app)


@pytest.mark.parametrize("correlate", [True, False], ids=["website", "mobile"])
def test_the_edge_id_is_kept_end_to_end(correlate):
    response = _client(correlate).get("/probe", headers={"X-Request-ID": EDGE})
    assert response.headers["X-Request-ID"] == EDGE
    assert response.json() == {"seen": EDGE, "log": EDGE}


@pytest.mark.parametrize("correlate", [True, False], ids=["website", "mobile"])
@pytest.mark.parametrize("bad", ["free text", EDGE + "0", "x" * 300, "a\tb", "../../etc"])
def test_a_malformed_id_is_replaced_never_echoed(correlate, bad):
    response = _client(correlate).get("/probe", headers={"X-Request-ID": bad})
    rid = response.headers["X-Request-ID"]
    assert rid != bad and UUID.fullmatch(rid)
    assert response.json() == {"seen": rid, "log": rid}
