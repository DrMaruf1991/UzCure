"""Recovery never signs an unverified replacement into the current session."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import Response

from app.core.auth_cookies import issue_csrf_token, reuse_or_issue_csrf_token, verify_csrf_token
from app.core.config import settings
from app.core.refresh_retry import make_refresh_retry_receipt, recover_refresh_retry
from app.core.security import (
    create_refresh_token,
    decode_refresh_token,
    encode_refresh_claims,
    sha256_hex,
)


@pytest.fixture
def rotation():
    csrf = issue_csrf_token(Response())
    request = SimpleNamespace(
        cookies={settings.CSRF_COOKIE_NAME: csrf}, headers={"X-CSRF-Token": csrf}
    )
    token, _, _ = create_refresh_token("4", "patient", "7", current_clinic_id=1)
    parent = sha256_hex("prior-token")
    receipt = make_refresh_retry_receipt(request, parent, token)
    return request, token, parent, receipt


def recover(rotation, **overrides):
    req, token, parent, original = rotation
    args = dict(
        request=req,
        receipt=original,
        parent_hash=parent,
        current_hash=sha256_hex(token),
        user_id=4,
        session_id=7,
    )
    args.update(overrides)
    return recover_refresh_retry(**args)


def test_roundtrip_survives_jsonb_key_reordering_without_storing_bearer(rotation):
    _, token, _, receipt = rotation
    receipt["claims"] = dict(reversed(list(receipt["claims"].items())))
    assert recover(rotation) == token
    assert token not in str(receipt)
    assert encode_refresh_claims(decode_refresh_token(token)) == token


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", 2),
        ("version", True),
        ("retry_until", 0),
        ("retry_until", float("nan")),
        ("retry_until", float("inf")),
        ("retry_until", True),
        ("retry_until", "tomorrow"),
        ("parent_token_hash", "wrong"),
        ("csrf_proof_hash", "wrong"),
        ("parent_token_hash", None),
        ("csrf_proof_hash", None),
        ("claims", None),
        ("claims", {}),
        ("claims", {"sub": "foreign", "exp": 1}),
    ],
)
def test_corrupt_receipt_fails_closed(rotation, field, value):
    receipt = deepcopy(rotation[3])
    receipt[field] = value
    assert recover(rotation, receipt=receipt) is None


@pytest.mark.parametrize(
    "override",
    [
        {"user_id": 8},
        {"session_id": 9},
        {"current_hash": "wrong"},
        {"receipt": None},
        {"receipt": []},
        {"receipt": "invalid"},
    ],
)
def test_receipt_never_crosses_current_identity(rotation, override):
    assert recover(rotation, **override) is None


def test_missing_double_submit_proof_disables_retry_receipt(rotation):
    req, token, parent, _ = rotation
    req.headers = {}
    assert make_refresh_retry_receipt(req, parent, token) is None
    assert recover(rotation) is None


@pytest.mark.parametrize("cookie", [None, "", "tampered.signature"])
def test_invalid_csrf_cookie_is_replaced_not_preserved(cookie):
    response = Response()
    token = reuse_or_issue_csrf_token(
        SimpleNamespace(cookies={settings.CSRF_COOKIE_NAME: cookie}), response
    )
    assert token != cookie
    assert verify_csrf_token(token, token)


def test_valid_csrf_cookie_remains_unchanged(rotation):
    req, _, _, _ = rotation
    response = Response()
    assert reuse_or_issue_csrf_token(req, response) == req.cookies[settings.CSRF_COOKIE_NAME]
    assert "set-cookie" not in response.headers


def test_retry_uses_the_same_configured_csrf_header_as_middleware(rotation, monkeypatch):
    req, token, parent, _ = rotation
    monkeypatch.setattr(settings, "CSRF_HEADER_NAME", "X-Clinic-CSRF")
    req.headers = {"X-Clinic-CSRF": req.cookies[settings.CSRF_COOKIE_NAME]}
    receipt = make_refresh_retry_receipt(req, parent, token)
    assert receipt is not None
    assert recover(rotation, receipt=receipt) == token
