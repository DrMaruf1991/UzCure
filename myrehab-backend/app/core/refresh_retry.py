"""A bounded, browser-proof-bound receipt for one refresh rotation.

Only the immediate parent token can recover its acknowledgement. The receipt
contains hashes and unsigned claims, never a usable refresh token. Callers must
hold the session row lock and recheck current identity and clinic grants.
"""

from datetime import datetime, timezone
import hmac

from fastapi import HTTPException, Request

from app.core.auth_cookies import verify_csrf_token
from app.core.config import settings
from app.core.security import decode_refresh_token, encode_refresh_claims, sha256_hex

REFRESH_RETRY_WINDOW_SECONDS = 10


def _browser_proof(request: Request) -> str | None:
    cookie = request.cookies.get(settings.CSRF_COOKIE_NAME)
    header = request.headers.get(settings.CSRF_HEADER_NAME) or request.headers.get(
        settings.CSRF_HEADER_NAME.lower()
    )
    return sha256_hex(cookie) if verify_csrf_token(cookie, header) else None


def make_refresh_retry_receipt(
    request: Request, parent_hash: str, refresh_token: str
) -> dict | None:
    proof = _browser_proof(request)
    if proof is None:
        return None
    return {
        "version": 1,
        "parent_token_hash": parent_hash,
        "csrf_proof_hash": proof,
        "retry_until": datetime.now(timezone.utc).timestamp() + REFRESH_RETRY_WINDOW_SECONDS,
        "claims": decode_refresh_token(refresh_token),
    }


def recover_refresh_retry(
    request: Request,
    receipt: dict | None,
    parent_hash: str,
    current_hash: str,
    user_id: int,
    session_id: int,
) -> str | None:
    proof = _browser_proof(request)
    if (
        proof is None
        or not isinstance(receipt, dict)
        or type(receipt.get("version")) is not int
        or receipt["version"] != 1
        or not isinstance(receipt.get("claims"), dict)
    ):
        return None
    try:
        now = datetime.now(timezone.utc).timestamp()
        until = receipt["retry_until"]
        if isinstance(until, bool) or not isinstance(until, (int, float)):
            return None
        if not now <= until <= now + REFRESH_RETRY_WINDOW_SECONDS:
            return None
        if not hmac.compare_digest(receipt["parent_token_hash"], parent_hash):
            return None
        if not hmac.compare_digest(receipt["csrf_proof_hash"], proof):
            return None
        token = encode_refresh_claims(receipt["claims"])
        if not hmac.compare_digest(sha256_hex(token), current_hash):
            return None
        claims = decode_refresh_token(token)
        if claims["sub"] != str(user_id) or claims["sid"] != str(session_id):
            return None
        return token
    except (KeyError, TypeError, ValueError, HTTPException):
        return None
