"""A burst refusal names WHO is blocked: the account, or the address.

Burst protection keys on rate_limit_identity(): `user:<id>` for a signed-in caller,
the IP only for anonymous traffic. Every 429 nevertheless said "IP temporarily
blocked" / "IP blocked for 5 minutes" (six copies in rate_middleware.py). Measured
live on preview 2026-10-08: a patient account was blocked after a 23-requests-per-
second burst while login from the same IP succeeded, so the message pointed whoever
debugged it at the wrong cause.
"""

from pathlib import Path

from app.core import rate_middleware
from app.core.rate_middleware import burst_refusal

SOURCE = Path(rate_middleware.__file__).read_text(encoding="utf-8")


def test_no_refusal_text_claims_an_ip_block():
    assert "IP temporarily blocked" not in SOURCE
    assert "IP blocked for 5 minutes" not in SOURCE


def test_one_builder_owns_every_burst_refusal():
    # Every 429 body of the burst middleware comes from burst_refusal(); no copy may drift.
    assert SOURCE.count('"code": "RATE_LIMITED"') <= 2, "burst 429 bodies must come from burst_refusal()"


def _body(identity: str, *, just_blocked: bool) -> dict:
    import json

    response = burst_refusal(identity, request_id="req-1", just_blocked=just_blocked, block_seconds=300)
    assert response.status_code == 429
    return json.loads(response.body)


def test_a_signed_in_caller_is_told_their_account_is_blocked():
    for just_blocked in (True, False):
        body = _body("user:42", just_blocked=just_blocked)
        message = body["error"]["message"]
        assert "account" in message and "IP" not in message and "address" not in message
        assert body["error"]["code"] == "RATE_LIMITED"
        assert body["retry_after_seconds"] == 300
        assert body["error"]["request_id"] == "req-1"


def test_an_anonymous_caller_is_told_their_address_is_blocked():
    for just_blocked in (True, False):
        message = _body("203.0.113.9", just_blocked=just_blocked)["error"]["message"]
        assert "address" in message and "account" not in message
