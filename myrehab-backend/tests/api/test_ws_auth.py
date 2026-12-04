"""Unit tests for WebSocket token extraction (SEC-004).

extract_ws_token must:
  * prefer the Sec-WebSocket-Protocol header (log-safe) and return the sentinel
    subprotocol to echo,
  * fall back to the deprecated ?token= query param (returning no subprotocol),
  * return (None, None) when neither is present,
  * ignore a header that lacks the sentinel.
"""

from app.api.deps.ws_auth import extract_ws_token, WS_BEARER_SUBPROTOCOL


class _FakeWS:
    def __init__(self, header_value=None):
        self.headers = {}
        if header_value is not None:
            self.headers["sec-websocket-protocol"] = header_value


def test_header_token_preferred_and_echoes_subprotocol():
    ws = _FakeWS(f"{WS_BEARER_SUBPROTOCOL}, the-jwt-token")
    token, sub = extract_ws_token(ws, query_token="QUERY_TOKEN_SHOULD_BE_IGNORED")
    assert token == "the-jwt-token"
    assert sub == WS_BEARER_SUBPROTOCOL


def test_header_token_order_independent():
    # token may be offered before the sentinel
    ws = _FakeWS(f"the-jwt-token, {WS_BEARER_SUBPROTOCOL}")
    token, sub = extract_ws_token(ws)
    assert token == "the-jwt-token"
    assert sub == WS_BEARER_SUBPROTOCOL


def test_query_fallback_when_no_header():
    ws = _FakeWS(None)
    token, sub = extract_ws_token(ws, query_token="QTOKEN")
    assert token == "QTOKEN"
    assert sub is None  # nothing to echo for the query path


def test_none_when_neither_present():
    ws = _FakeWS(None)
    assert extract_ws_token(ws, query_token=None) == (None, None)


def test_header_without_sentinel_is_ignored():
    # a header that does not carry our sentinel must not be treated as a token
    ws = _FakeWS("some.other.protocol")
    token, sub = extract_ws_token(ws, query_token="QTOKEN")
    assert token == "QTOKEN"  # falls back to query
    assert sub is None


def test_header_with_only_sentinel_yields_no_token():
    ws = _FakeWS(WS_BEARER_SUBPROTOCOL)
    token, sub = extract_ws_token(ws, query_token="QTOKEN")
    # only the sentinel, no token value -> fall back to query
    assert token == "QTOKEN"
    assert sub is None
