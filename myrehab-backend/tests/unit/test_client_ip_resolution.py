"""The rate-limit key must identify the CALLER, and must not be forgeable.

THE DEFECT THIS PINS
--------------------
Rate limiting did not work in production. Measured live 2026-07-26 against
myrehab-api (ENVIRONMENT=production, no bypass IPs, no disable flags):

  * 27 rapid failed logins from one client -> 0 x 429, against 5/minute. The
    401s prove the handler ran, so the limiter ran and did not block.
  * 130 requests from one client -> 0 x 429, against the middleware's
    100/minute-per-IP limit.

Not a wiring problem: RateLimitMiddleware, the RateLimitExceeded handler,
app.state.limiter and decorator order were all in place, and under production's
exact config a FixedWindowRateLimiter provably blocks the 6th of 5/minute.

The KEY was the defect. Both limiters used `request.client.host` and slowapi's
`get_remote_address` does the same. Behind Azure App Service that is the
platform's front end, not the caller, so no per-client bucket accumulated.
`X-Forwarded-For` appeared nowhere in the request path.

TWO WAYS TO GET THE FIX WRONG, both pinned below:

  1. Trusting the LEFT-most X-Forwarded-For entry. A caller can send that header
     themselves; Azure appends to it. Rotating it per request puts every request
     in its own bucket again — now attacker-controlled, which is strictly worse
     than merely useless. The resolver walks in from the RIGHT.
  2. Not stripping the ``:port`` Azure appends. The port changes per connection,
     so the key would be unique per request — reproducing the original bug
     exactly while looking fixed.
"""

from __future__ import annotations

import pytest

from app.core.client_ip import client_ip_condition, resolve_client_ip


class _Client:
    def __init__(self, host):
        self.host = host


class _Req:
    """Minimal stand-in for a Starlette Request."""

    def __init__(self, xff: str | None = None, peer: str | None = "10.0.0.5"):
        h = {}
        if xff is not None:
            h["x-forwarded-for"] = xff
        self.headers = h
        self.client = _Client(peer) if peer else None


def test_the_azure_ip_port_format_is_reduced_to_the_ip(monkeypatch):
    """THE BUG THAT WOULD LOOK FIXED AND ISN'T.

    Azure sends `X-Forwarded-For: <ip>:<port>` and the port changes on every
    connection. Keeping it yields a unique key per request — exactly the
    original defect.
    """
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    assert resolve_client_ip(_Req("203.0.113.7:51514")) == "203.0.113.7"
    assert resolve_client_ip(_Req("203.0.113.7:9")) == "203.0.113.7"
    # Same caller, different ephemeral ports -> ONE key, or nothing accumulates.
    keys = {resolve_client_ip(_Req(f"203.0.113.7:{p}")) for p in (1024, 2048, 55000)}
    assert keys == {"203.0.113.7"}, "the port must not vary the key"


def test_a_forged_left_most_entry_cannot_change_the_key(monkeypatch):
    """THE SECURITY TRAP.

    A caller supplies `X-Forwarded-For: <anything>`; Azure appends the address it
    actually observed. Taking the left-most entry would let an attacker rotate
    the value and bypass rate limiting entirely. The right-most entry is the one
    the trusted proxy wrote.
    """
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)

    forged = [
        "1.1.1.1, 203.0.113.7:5000",
        "2.2.2.2, 203.0.113.7:5001",
        "9.9.9.9, 8.8.8.8, 203.0.113.7:5002",
    ]
    resolved = {resolve_client_ip(_Req(x)) for x in forged}

    assert resolved == {"203.0.113.7"}, "a caller-supplied entry must not move the key"


def test_a_single_entry_is_used_as_the_client(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    assert resolve_client_ip(_Req("198.51.100.22")) == "198.51.100.22"


def test_extra_trusted_hops_skip_further_right(monkeypatch):
    """Adding a CDN must be a config change, not a silent security regression."""
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "2")
    # client, cdn, azure  -> with 2 trusted hops the CDN's entry is the client's
    assert resolve_client_ip(_Req("203.0.113.7, 70.70.70.70, 10.0.0.1")) == "70.70.70.70"


def test_falls_back_to_the_peer_when_no_forwarded_header(monkeypatch):
    """Honest degradation: report what the app can actually see."""
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    assert resolve_client_ip(_Req(None, peer="192.0.2.44")) == "192.0.2.44"


def test_a_malformed_entry_does_not_produce_a_unique_key(monkeypatch):
    """A garbage entry must fall back, not pass through.

    Passing an unparseable value straight through would reintroduce
    one-bucket-per-request if the garbage varied.
    """
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    a = resolve_client_ip(_Req("not-an-ip", peer="192.0.2.44"))
    b = resolve_client_ip(_Req("also/garbage", peer="192.0.2.44"))
    assert a == b == "192.0.2.44"


def test_ipv6_is_not_mangled_by_port_stripping(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    assert resolve_client_ip(_Req("2001:db8::1")) == "2001:db8::1"
    assert resolve_client_ip(_Req("[2001:db8::1]:443")) == "2001:db8::1"


def test_no_client_and_no_header_is_reported_as_unknown(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    assert resolve_client_ip(_Req(None, peer=None)) == "unknown"


def test_resolution_never_raises_on_a_hostile_request(monkeypatch):
    """IP resolution sits in front of every request; it must not be able to 500."""
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)

    class _Hostile:
        @property
        def headers(self):
            raise RuntimeError("boom")

        client = _Client("192.0.2.9")

    assert resolve_client_ip(_Hostile()) == "192.0.2.9"


def test_the_condition_report_says_how_the_client_was_identified(monkeypatch):
    """The original defect was invisible because nothing reported the key source."""
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)

    with_xff = client_ip_condition(_Req("203.0.113.7:5000"))
    assert with_xff["source"] == "x_forwarded_for"
    assert with_xff["forwarded_entries"] == 1
    assert with_xff["identifies_client"] is True

    without = client_ip_condition(_Req(None, peer="10.0.0.5"))
    assert without["source"] == "transport_peer"
    assert without["forwarded_entries"] == 0


@pytest.mark.parametrize("hops", ["", "not-a-number"])
def test_a_bad_trusted_hops_setting_falls_back_to_the_safe_default(monkeypatch, hops):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", hops)
    assert resolve_client_ip(_Req("1.1.1.1, 203.0.113.7:1")) == "203.0.113.7"


def test_the_limiter_key_function_uses_the_resolver(monkeypatch):
    """End-to-end: the slowapi key func must benefit, or the fix is unwired.

    This is the assertion that would have caught the original defect: it pins
    that two requests from ONE caller on different ephemeral ports share a key.
    """
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    monkeypatch.delenv("RATE_LIMIT_BYPASS_IPS", raising=False)
    from app.core.rate_limit import _get_rate_limit_key

    k1 = _get_rate_limit_key(_Req("203.0.113.7:40001"))
    k2 = _get_rate_limit_key(_Req("203.0.113.7:40002"))
    assert k1 == k2 == "203.0.113.7"


# ── shared rate-limit identity ──────────────────────────────────────────────
#
# A clinic sits behind ONE NAT'd IP. rate_limit.py fixed that for the slowapi
# decorators (SYS-08) by keying on `user:<id>`; the MIDDLEWARE limiter never got
# the same fix and stayed per-IP at 100/min. Measured on production 2026-07-26:
# 10 concurrent clinicians across 4 accounts at 4 req/s -> 43% of requests 429'd,
# including a patient account that had done nothing.
#
# Tuning the number cannot fix it — the next larger clinic breaks again. These
# tests pin the KEY, and that BOTH limiters derive it from one function.


def _authed(token: str, xff="203.0.113.7:5000"):
    r = _Req(xff)
    r.headers["Authorization"] = f"Bearer {token}"
    return r


def _token(sub: str) -> str:
    import jwt as pyjwt

    from app.core.security import settings

    return pyjwt.encode({"sub": sub}, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def test_two_clinicians_behind_one_nat_do_not_share_a_bucket(monkeypatch):
    """THE PRODUCTION DEFECT, in one assertion."""
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    from app.core.client_ip import rate_limit_identity

    a = rate_limit_identity(_authed(_token("11")))
    b = rate_limit_identity(_authed(_token("22")))

    assert a == "user:11"
    assert b == "user:22"
    assert a != b, "clinicians sharing an IP must not share a rate-limit bucket"


def test_the_same_clinician_is_one_bucket_across_connections(monkeypatch):
    """Per-user must not degrade into per-request."""
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    from app.core.client_ip import rate_limit_identity

    k1 = rate_limit_identity(_authed(_token("11"), xff="203.0.113.7:40001"))
    k2 = rate_limit_identity(_authed(_token("11"), xff="203.0.113.7:40002"))
    assert k1 == k2 == "user:11"


def test_unauthenticated_traffic_still_keys_on_ip(monkeypatch):
    """Brute force happens before there is a user; login/OTP must stay IP-keyed."""
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    from app.core.client_ip import rate_limit_identity

    assert rate_limit_identity(_Req("203.0.113.7:5000")) == "203.0.113.7"


def test_a_forged_token_cannot_escape_the_ip_bucket(monkeypatch):
    """Otherwise the fix becomes a rate-limit bypass.

    If an invalid token yielded a per-token identity, an attacker would mint a
    fresh garbage token per request and never be limited — worse than the bug.
    """
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    from app.core.client_ip import rate_limit_identity

    forged = [
        rate_limit_identity(_authed("garbage-token-1")),
        rate_limit_identity(_authed("garbage-token-2")),
        rate_limit_identity(
            _authed("eyJhbGciOiJIUzI1NiJ9.e30.wrong-signature")  # pragma: allowlist secret
        ),
    ]
    assert set(forged) == {"203.0.113.7"}, "invalid tokens must collapse to the IP bucket"


def test_both_limiters_derive_identity_from_the_same_function():
    """Pins the structural root.

    The NAT fix existed in one limiter and not the other for exactly as long as
    each had its own copy of the key logic. A second copy reappearing fails here.
    """
    import inspect

    from app.core import rate_limit, rate_middleware

    assert "rate_limit_identity(request)" in inspect.getsource(rate_limit._get_rate_limit_key)
    mw = inspect.getsource(rate_middleware)
    assert "identity = rate_limit_identity(request)" in mw
    assert 'f"rate:{identity}"' in mw, "ordinary requests must key on identity, not IP"
    assert 'f"rate:plan-status:{identity}"' in mw, "status reads must use the same authenticated identity"
    assert 'f"rate:{client_ip}"' not in mw, "the per-IP minute key must be gone"
    assert 'f"burst:{client_ip}"' not in mw, "burst protection must not key on IP either"
    # And no second JWT decode anywhere in the key path.
    assert "pyjwt.decode" not in inspect.getsource(rate_limit)


def test_burst_block_is_scoped_to_the_offender_not_the_clinic():
    """One clinician clicking fast must not lock out their colleagues.

    Burst protection blocks for 300s. Keyed on IP, that is a five-minute outage
    for every clinician behind the same NAT, caused by one person.
    """
    import inspect

    from app.core import rate_middleware

    src = inspect.getsource(rate_middleware)
    assert "limiter.block_ip(burst_identity, 300)" in src
    assert "limiter.block_ip(client_ip, 300)" not in src
    assert "limiter.is_blocked(burst_identity)" in src


# -- the web app authenticates with a cookie, not a Bearer header -------------
#
# Reproduced on staging 2026-09-29 (multi-clinic gate): 11 doctor web sessions
# behind one IP polling their generation jobs got HTTP 429 on
# GET /api/plans/jobs/{id} from the application limiter. rate_limit_identity
# only read `Authorization: Bearer`; the web session is the httpOnly `mr_at`
# cookie (deps.get_token_from_request reads cookies first), so every web request
# fell back to the IP and a clinic's doctors shared one 100/min bucket - the
# SYS-08 defect this file already names, alive for the web app.


def _cookie_authed(token: str, name: str = "mr_at", xff="203.0.113.7:5000"):
    r = _Req(xff)
    r.cookies = {name: token}
    return r


def test_two_web_clinicians_behind_one_nat_do_not_share_a_bucket(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    from app.core.client_ip import rate_limit_identity
    from app.core.config import get_settings

    name = get_settings().COOKIE_NAME_ACCESS
    assert rate_limit_identity(_cookie_authed(_token("11"), name)) == "user:11"
    assert rate_limit_identity(_cookie_authed(_token("22"), name)) == "user:22"


def test_the_legacy_access_cookie_is_read_too(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    from app.core.client_ip import rate_limit_identity

    assert rate_limit_identity(_cookie_authed(_token("33"), "access_token")) == "user:33"


def test_a_forged_cookie_cannot_escape_the_ip_bucket(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    from app.core.client_ip import rate_limit_identity
    from app.core.config import get_settings

    name = get_settings().COOKIE_NAME_ACCESS
    assert {rate_limit_identity(_cookie_authed(t, name)) for t in ("x1", "x2", "a.b.c")} == {"203.0.113.7"}
