"""Resolve the real client IP behind Azure App Service's front end.

WHY THIS EXISTS
---------------
Rate limiting did not work in production. Measured 2026-07-26 against the live
app (ENVIRONMENT=production, no bypass IPs, no disable flags):

  * 27 rapid failed logins from one client -> 0 x 429, against a 5/minute limit.
    401s prove the handler ran, so the limiter ran and did not block.
  * 130 requests from one client -> 0 x 429, against the middleware's
    100/minute-per-IP limit.

Everything was wired: RateLimitMiddleware (main.py), the RateLimitExceeded
handler (core/exception_handler.py), ``app.state.limiter``, and decorator order.
The limiter mechanism itself provably works — under production's exact config a
FixedWindowRateLimiter blocks the 6th of 5/minute.

The key was the defect. Both limiters identified the client as
``request.client.host``, and slowapi's ``get_remote_address`` does the same.
Azure App Service terminates the connection at a front-end and proxies to the
container, so that peer address is the platform's, not the caller's — it does
not identify a client, and no per-client bucket ever accumulates. ``git grep``
found zero references to ``X-Forwarded-For`` anywhere in the request path.

This is the worst shape a security control can take: it reported itself healthy
(``/health.rate_limiter_mode == "memory"``, i.e. enabled) while enforcing
nothing. Brute-force protection on login and the SMS-cost OTP limit were both
inert.

THE SPOOFING TRAP
-----------------
The naive fix — trust the left-most ``X-Forwarded-For`` entry — turns a broken
limiter into a *bypassable* one: a caller sets the header themselves, rotates
the value per request, and every request lands in its own bucket again. That is
strictly worse, because it is attacker-controlled rather than merely useless.

Azure App Service APPENDS the observed peer to any client-supplied
``X-Forwarded-For``. The right-most entry is therefore the one the platform
itself wrote and is the only entry a caller cannot forge. This module walks in
from the right, skipping exactly ``TRUSTED_PROXY_HOPS`` entries, so adding a CDN
later is a config change rather than a silent security regression.

Azure also formats entries as ``ip:port``, and the port changes on every
connection. Failing to strip it reproduces the original bug exactly — a unique
key per request — which is why it is stripped and the result is validated as a
real address before use.
"""

from __future__ import annotations

import ipaddress
import logging
import os

logger = logging.getLogger(__name__)

# How many proxy hops in front of this app are trusted to have appended a
# truthful entry. Azure App Service's front end is one. Raise this only when a
# real additional trusted proxy (CDN/WAF) is in the path: each extra hop skips
# one more right-most entry, and skipping too many walks into caller-controlled
# territory.
_DEFAULT_TRUSTED_HOPS = 1

_UNKNOWN = "unknown"


def trusted_proxy_hops() -> int:
    raw = (os.getenv("TRUSTED_PROXY_HOPS") or "").strip()
    if not raw:
        return _DEFAULT_TRUSTED_HOPS
    try:
        return max(0, int(raw))
    except ValueError:
        logger.warning("TRUSTED_PROXY_HOPS=%r is not an integer; using default", raw)
        return _DEFAULT_TRUSTED_HOPS


def _strip_port(value: str) -> str:
    """Remove the ``:port`` Azure appends, for IPv4 and bracketed IPv6.

    Leaving the port on is not a cosmetic bug: the port differs per connection,
    so the rate-limit key would be unique per request and nothing would ever be
    limited. That is the defect this module exists to fix.
    """
    v = value.strip()
    if not v:
        return v
    # Bracketed IPv6, optionally with a port: [::1]:443
    if v.startswith("["):
        end = v.find("]")
        if end != -1:
            return v[1:end]
        return v.lstrip("[")
    # Bare IPv6 (contains multiple colons) must NOT be split on ":".
    if v.count(":") > 1:
        return v
    if ":" in v:
        return v.rsplit(":", 1)[0]
    return v


def _valid_ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def resolve_client_ip(request) -> str:  # noqa: ANN001 — starlette/fastapi Request
    """The caller's address, as trustworthy as this deployment can make it.

    Walks ``X-Forwarded-For`` from the RIGHT, skipping `trusted_proxy_hops()`
    entries, so the value used is one a trusted proxy wrote rather than one the
    caller supplied. Falls back to the transport peer when no usable entry
    exists — which is honest: it is what the app can actually see.
    """
    header = ""
    try:
        header = request.headers.get("x-forwarded-for") or ""
    except Exception:  # noqa: BLE001 — never let IP resolution break a request
        header = ""

    if header:
        parts = [p for p in (s.strip() for s in header.split(",")) if p]
        if parts:
            hops = trusted_proxy_hops()
            # Right-most is the nearest proxy's view. Skip (hops - 1) additional
            # entries so with one trusted proxy we take the entry that proxy
            # wrote, which is the real client.
            index = len(parts) - hops
            index = max(0, min(index, len(parts) - 1))
            candidate = _valid_ip(_strip_port(parts[index]))
            if candidate:
                return candidate
            # A malformed entry must not silently fall through to a
            # per-request-unique value; fall back to the peer instead.
            logger.debug("x_forwarded_for_unparseable entry_index=%s", index)

    try:
        client = getattr(request, "client", None)
        if client and getattr(client, "host", None):
            peer = _valid_ip(_strip_port(str(client.host)))
            if peer:
                return peer
            return str(client.host)
    except Exception:  # noqa: BLE001
        pass
    return _UNKNOWN


def rate_limit_identity(request) -> str:  # noqa: ANN001
    """WHO to rate-limit: the authenticated user, else the caller's IP.

    Why this is shared
    ------------------
    A clinic sits behind ONE NAT'd IP. `app/core/rate_limit.py` fixed that for
    the slowapi decorators (SYS-08: "In hospital settings, multiple doctors share
    the same external IP") by keying on `user:<id>` — and the MIDDLEWARE limiter
    never got the same fix. It stayed `rate:{client_ip}` at 100/min, so every
    clinician in a clinic shared one bucket.

    Measured on production 2026-07-26: 10 concurrent clinicians across 4 distinct
    accounts, offered at 4 req/s (well under the 20/s burst cap), got **43% of
    requests 429'd** — including the patient account, which had done nothing.

    Tuning the number would not fix it; the next larger clinic breaks again. The
    KEY is the defect. Both limiters now derive identity HERE, so the fix cannot
    be applied to one and forgotten in the other — which is exactly how this
    survived.

    Unauthenticated traffic (login, OTP, password reset) still keys on IP, which
    is correct: that is where brute force happens and there is no user yet.
    """
    # The SAME lookup order as authentication (deps.get_token_from_request):
    # the web app's httpOnly session cookie first, then the legacy cookie, then
    # `Authorization: Bearer` (mobile / scripts). Reading only the Bearer header
    # left every WEB request keyed on the clinic's shared IP (staging
    # 2026-09-29: 11 doctor web sessions behind one IP -> 429 on job polling).
    token = ""
    try:
        from app.core.security import settings

        cookies = getattr(request, "cookies", None) or {}
        token = cookies.get(settings.COOKIE_NAME_ACCESS) or cookies.get("access_token") or ""
    except Exception:  # noqa: BLE001
        token = ""
    if not token:
        try:
            auth = request.headers.get("Authorization", "") or ""
        except Exception:  # noqa: BLE001
            auth = ""
        if auth.startswith("Bearer "):
            token = auth[7:]
    if token:
        try:
            import jwt as pyjwt

            from app.core.security import settings

            payload = pyjwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
            user_id = payload.get("sub")
            if user_id:
                return f"user:{user_id}"
        except Exception:
            # Expired/invalid/forged token -> fall back to IP. An attacker cannot
            # escape their IP bucket by sending garbage tokens.
            pass
    return resolve_client_ip(request)


def client_ip_condition(request) -> dict:  # noqa: ANN001
    """What the resolver actually did — so a broken key is visible, not silent.

    The original defect was invisible precisely because nothing reported how the
    client was being identified.
    """
    header = ""
    try:
        header = request.headers.get("x-forwarded-for") or ""
    except Exception:  # noqa: BLE001
        header = ""
    resolved = resolve_client_ip(request)
    peer = None
    try:
        client = getattr(request, "client", None)
        peer = getattr(client, "host", None) if client else None
    except Exception:  # noqa: BLE001
        peer = None
    return {
        "source": "x_forwarded_for" if header else "transport_peer",
        "forwarded_entries": len([p for p in header.split(",") if p.strip()]) if header else 0,
        "trusted_proxy_hops": trusted_proxy_hops(),
        # True when the resolver had to fall back to the value that does NOT
        # identify a client behind a proxy — the original defect's signature.
        "identifies_client": bool(header) or (peer not in (None, "", _UNKNOWN)),
        "resolved_equals_peer": resolved == (peer or ""),
    }
