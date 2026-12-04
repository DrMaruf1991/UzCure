"""WebSocket authentication token extraction (SEC-004).

Passing a JWT in the WebSocket URL query string (``?token=...``) leaks it into
access logs, reverse-proxy logs, browser history, and telemetry. The log-safe
mechanism is the ``Sec-WebSocket-Protocol`` handshake header: the client offers
two subprotocol tokens — a fixed sentinel and the access token — and the server
reads the token from the header (never the URL) and echoes the sentinel back to
complete the handshake.

Wire format (client side):
    new WebSocket(url, ["myrehab.bearer.v1", "<ACCESS_JWT>"])

Server side:
    token, accept_subprotocol = extract_ws_token(websocket)
    await websocket.accept(subprotocol=accept_subprotocol)

The query-string path is still accepted as a DEPRECATED fallback so existing
clients keep working during the transition; new/updated clients use the header
and the token never appears in a URL. When the token arrives via the header the
URL carries no secret at all.
"""

from __future__ import annotations

from typing import Optional, Tuple

from starlette.websockets import WebSocket

# Fixed sentinel subprotocol the client offers alongside the token. Echoed back on
# accept() to satisfy the WebSocket handshake (a server must select one of the
# offered subprotocols). Versioned so the scheme can evolve.
WS_BEARER_SUBPROTOCOL = "myrehab.bearer.v1"


def _token_from_subprotocol(websocket: WebSocket) -> Optional[str]:
    """Return the access token offered via Sec-WebSocket-Protocol, if present.

    The header is a comma-separated list of offered subprotocols. We expect the
    fixed sentinel plus the token; the token is the first offered value that is
    not the sentinel.
    """
    raw = websocket.headers.get("sec-websocket-protocol")
    if not raw:
        return None
    offered = [p.strip() for p in raw.split(",") if p.strip()]
    if WS_BEARER_SUBPROTOCOL not in offered:
        return None
    for value in offered:
        if value != WS_BEARER_SUBPROTOCOL:
            return value
    return None


def extract_ws_token(
    websocket: WebSocket, query_token: Optional[str] = None
) -> Tuple[Optional[str], Optional[str]]:
    """Resolve the WebSocket auth token without leaking it into the URL.

    Returns ``(token, accept_subprotocol)``:
      * token — the access JWT, taken from the ``Sec-WebSocket-Protocol`` header
        (preferred, log-safe) or, as a DEPRECATED fallback, the ``query_token``
        passed in from the endpoint's ``?token=`` query parameter.
      * accept_subprotocol — the subprotocol the caller must pass to
        ``websocket.accept(subprotocol=...)`` to complete the handshake when the
        token came via the header (``WS_BEARER_SUBPROTOCOL``); ``None`` when the
        query fallback was used (nothing to echo).
    """
    header_token = _token_from_subprotocol(websocket)
    if header_token:
        return header_token, WS_BEARER_SUBPROTOCOL
    return query_token, None
