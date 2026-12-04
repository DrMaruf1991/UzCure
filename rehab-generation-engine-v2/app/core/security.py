"""
UzCure Security Module - Enhanced RBAC
========================================
- JWT with sub=user_id and role
- Multi-role support: require_roles(["doctor", "admin"])
- Doctor verification enforcement
- Strict ownership guards
"""

from datetime import datetime, timedelta, timezone
from typing import Optional
import uuid
import hashlib

from fastapi import HTTPException, status
from fastapi.security import OAuth2PasswordBearer
import jwt
from jwt.exceptions import InvalidTokenError as JWTError
import bcrypt

from app.core.config import settings

# OAuth2 scheme for token extraction
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

# Password hashing — bcrypt used directly (passlib is EOL/unmaintained and does
# not support current Python; it was only ever a thin wrapper over this same
# bcrypt backend, so the on-disk hash format ($2b$…) is byte-for-byte identical
# and every existing stored hash keeps verifying).
# M-07: explicit cost factor (OWASP minimum=10, recommended=12).
_BCRYPT_ROUNDS = 12
# bcrypt only considers the first 72 BYTES of a password (a hard algorithm
# limit). passlib silently truncated to 72 bytes; we replicate that exactly so
# (a) passlib-era hashes of long passwords still verify and (b) a >72-byte
# password never raises, regardless of the installed bcrypt version.


def parse_positive_int_claim(value: object) -> int:
    """Parse a JWT identifier without accepting booleans, floats, or signs."""
    if isinstance(value, bool):
        raise ValueError("boolean is not an integer claim")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str) and value.isascii() and value.isdigit():
        parsed = int(value)
    else:
        raise ValueError("claim is not a strict integer")
    if parsed <= 0:
        raise ValueError("claim must be positive")
    return parsed


_BCRYPT_MAX_BYTES = 72


def _bcrypt_input(password: str) -> bytes:
    """Encode + truncate a password to bcrypt's 72-byte input, matching passlib."""
    return password.encode("utf-8")[:_BCRYPT_MAX_BYTES]


# =============================================================================
# PASSWORD UTILITIES
# =============================================================================


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain password against a stored bcrypt hash.

    Returns False (never raises) for a non-bcrypt stored value — e.g. the
    ``!PENDING_REGISTRATION`` / ``DELETED_GDPR`` sentinels — since
    ``bcrypt.checkpw`` raises ``ValueError`` on a malformed hash (P2-9: a 500
    must not leak from a failed login/verify).
    """
    try:
        return bcrypt.checkpw(_bcrypt_input(plain_password), hashed_password.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def get_password_hash(password: str) -> str:
    """Hash a password for storage (bcrypt, cost factor 12)."""
    return bcrypt.hashpw(_bcrypt_input(password), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode(
        "utf-8"
    )


def sha256_hex(value: str) -> str:
    """Generate SHA256 hex digest of a string."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# =============================================================================
# TOKEN CREATION
# =============================================================================


def create_access_token(
    subject: str,
    role: str,
    is_verified: bool = False,
    current_clinic_id: Optional[int] = None,
    sid: Optional[str] = None,
    expires_delta: Optional[timedelta] = None,
    workspace_read_only: bool = False,
    workspace_session: bool = False,
) -> str:
    """
    Create JWT access token.

    Payload includes:
    - sub: user_id (string)
    - role: patient|doctor|admin
    - is_verified: bool (for doctors — populated from Doctor.is_verified)
    - sid: user_sessions.id (string) — used to bump last_seen on each request
    - exp: expiration timestamp
    """
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    payload = {
        "sub": subject,
        "role": role,
        "type": "access",
        "is_verified": is_verified,
        "current_clinic_id": current_clinic_id,
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    if sid is not None:
        payload["sid"] = sid
    if workspace_read_only:
        payload["workspace_read_only"] = True
    # Marks a session opened through /auth/workspace-access. Its clinic was
    # resolved and access-checked by the server at sign-in and signed into this
    # token, so the request layer trusts it over the clinic the request host
    # resolves to — see api/deps/__init__.py.
    #
    # Deliberately SEPARATE from workspace_read_only. That flag used to carry
    # both meanings, so making these sessions writable also removed their
    # ability to carry their own clinic, and every clinic-scoped reviewer role
    # started answering 401. Two facts, two claims.
    if workspace_session:
        payload["workspace_session"] = True
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_refresh_token(
    subject: str,
    role: str,
    sid: str,
    expires_days: int = 30,
    *,
    current_clinic_id: Optional[int] = None,
    workspace_session: bool = False,
    workspace_read_only: bool = False,
) -> tuple[str, str, datetime]:
    """
    Create JWT refresh token with session binding.

    Returns: (token, jti, expires_at)
    """
    jti = str(uuid.uuid4())
    expires_at = datetime.now(timezone.utc) + timedelta(days=expires_days)

    payload = {
        "sub": subject,
        "role": role,
        "type": "refresh",
        "sid": sid,
        "jti": jti,
        "exp": expires_at,
        "iat": datetime.now(timezone.utc),
        "session_context_version": 1,
        "current_clinic_id": current_clinic_id,
        "workspace_session": workspace_session,
        "workspace_read_only": workspace_read_only,
    }

    token = encode_refresh_claims(payload)
    return token, jti, expires_at


def encode_refresh_claims(payload: dict) -> str:
    """Canonical signing permits a durable receipt without storing a bearer token."""
    return jwt.encode(
        dict(sorted(payload.items())), settings.SECRET_KEY, algorithm=settings.ALGORITHM
    )


# =============================================================================
# TOKEN DECODING
# =============================================================================


def decode_token(token: str) -> dict:
    """Decode a signed, unexpired access token with required core claims."""
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            options={"require": ["sub", "exp"]},
        )
        token_type = payload.get("type")
        if token_type not in (None, "access"):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        if token_type is None:
            cutoff = settings.LEGACY_UNTYPED_ACCESS_TOKENS_UNTIL
            if cutoff is None:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token"
                )
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) >= cutoff:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token"
                )
        exp = payload.get("exp")
        if isinstance(exp, bool) or not isinstance(exp, (int, float)):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        return payload
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )


def decode_refresh_token(token: str) -> dict:
    """Decode refresh token with type validation."""
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            options={"require": ["type", "sub", "sid", "jti", "exp"]},
        )
        if payload.get("type") != "refresh":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token type"
            )
        return payload
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        )
