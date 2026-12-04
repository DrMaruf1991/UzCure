"""
Tests for Authentication and Security — JWT tokens, password hashing, OTP.
=========================================================================
This module tests the security primitives that protect the entire platform.
Failures here could lead to unauthorized access to patient data (HIPAA breach).

We test:
1. JWT access token creation and verification
2. JWT refresh token creation and verification
3. Password hashing (bcrypt)
4. Token expiry and signature validation
5. OTP generation and verification (in-memory fallback mode)
"""

import pytest
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import jwt as pyjwt


# ---------------------------------------------------------------------------
# Environment setup for test isolation
# ---------------------------------------------------------------------------
# These must be set BEFORE importing app modules that read settings at import time.
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///test_myrehab.db")

from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    decode_refresh_token,
    verify_password,
    get_password_hash,
    sha256_hex,
)
from app.core.config import settings


# ===========================================================================
# PASSWORD HASHING
# ===========================================================================


class TestPasswordHashing:
    """Test bcrypt password hashing and verification."""

    def test_hash_password_returns_string(self):
        hashed = get_password_hash("SecureP@ss123")
        assert isinstance(hashed, str)
        assert len(hashed) > 0

    def test_hash_is_not_plaintext(self):
        password = "SecureP@ss123"
        hashed = get_password_hash(password)
        assert hashed != password

    def test_verify_correct_password_returns_true(self):
        password = "SecureP@ss123"
        hashed = get_password_hash(password)
        assert verify_password(password, hashed) is True

    def test_verify_wrong_password_returns_false(self):
        hashed = get_password_hash("CorrectPassword")
        assert verify_password("WrongPassword", hashed) is False

    def test_same_password_produces_different_hashes(self):
        """Bcrypt uses random salt, so same password should produce different hashes."""
        password = "SecureP@ss123"
        hash1 = get_password_hash(password)
        hash2 = get_password_hash(password)
        assert hash1 != hash2
        # But both should verify correctly
        assert verify_password(password, hash1) is True
        assert verify_password(password, hash2) is True

    def test_verify_with_invalid_hash_returns_false(self):
        """Non-bcrypt hashes should return False, not crash."""
        assert verify_password("password", "!PENDING_REGISTRATION") is False

    def test_verify_with_none_hash_returns_false(self):
        """None/empty hash should return False gracefully."""
        assert verify_password("password", "") is False

    def test_hash_uses_bcrypt_scheme(self):
        hashed = get_password_hash("test")
        assert hashed.startswith("$2b$") or hashed.startswith("$2a$")


# ===========================================================================
# SHA256 HEX
# ===========================================================================


class TestSHA256Hex:
    """Test SHA256 hex digest utility."""

    def test_returns_64_char_hex(self):
        result = sha256_hex("test")
        assert len(result) == 64
        assert all(c in "0123456789abcdef" for c in result)

    def test_deterministic(self):
        assert sha256_hex("hello") == sha256_hex("hello")

    def test_different_inputs_different_hashes(self):
        assert sha256_hex("hello") != sha256_hex("world")


# ===========================================================================
# JWT ACCESS TOKEN
# ===========================================================================


class TestJWTAccessToken:
    """Test JWT access token creation and decoding."""

    def test_create_access_token_returns_string(self):
        token = create_access_token(subject="user123", role="patient")
        assert isinstance(token, str)
        assert len(token) > 0

    def test_access_token_contains_required_claims(self):
        token = create_access_token(
            subject="user123",
            role="doctor",
            is_verified=True,
            current_clinic_id=42,
        )
        payload = decode_token(token)
        assert payload["sub"] == "user123"
        assert payload["role"] == "doctor"
        assert payload["is_verified"] is True
        assert payload["current_clinic_id"] == 42
        assert "exp" in payload
        assert "iat" in payload

    def test_access_token_default_is_verified_false(self):
        token = create_access_token(subject="user123", role="patient")
        payload = decode_token(token)
        assert payload["is_verified"] is False

    def test_access_token_default_clinic_id_none(self):
        token = create_access_token(subject="user123", role="patient")
        payload = decode_token(token)
        assert payload["current_clinic_id"] is None

    def test_access_token_expiry_matches_settings(self):
        token = create_access_token(subject="user123", role="patient")
        payload = decode_token(token)
        exp = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
        iat = datetime.fromtimestamp(payload["iat"], tz=timezone.utc)
        delta = exp - iat
        # Should be close to the configured access-token lifetime.
        expected_minutes = settings.ACCESS_TOKEN_EXPIRE_MINUTES
        assert abs(delta.total_seconds() - expected_minutes * 60) < 5

    def test_default_access_token_lifetime_is_24_hours(self):
        token = create_access_token(subject="user123", role="patient")
        payload = decode_token(token)
        exp = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
        iat = datetime.fromtimestamp(payload["iat"], tz=timezone.utc)

        assert abs((exp - iat).total_seconds() - 86_400) < 5

    def test_access_token_custom_expiry(self):
        token = create_access_token(
            subject="user123",
            role="patient",
            expires_delta=timedelta(minutes=5),
        )
        payload = decode_token(token)
        exp = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
        iat = datetime.fromtimestamp(payload["iat"], tz=timezone.utc)
        delta = exp - iat
        assert abs(delta.total_seconds() - 300) < 5

    def test_access_token_uses_configured_algorithm(self):
        token = create_access_token(subject="user123", role="patient")
        # Decode without verification to check header
        header = pyjwt.get_unverified_header(token)
        assert header["alg"] == settings.ALGORITHM


# ===========================================================================
# JWT REFRESH TOKEN
# ===========================================================================


class TestJWTRefreshToken:
    """Test JWT refresh token creation and decoding."""

    def test_create_refresh_token_returns_tuple(self):
        result = create_refresh_token(subject="user123", role="patient", sid="session1")
        assert isinstance(result, tuple)
        assert len(result) == 3

    def test_refresh_token_contains_required_claims(self):
        token, jti, expires_at = create_refresh_token(
            subject="user123", role="patient", sid="session1"
        )
        payload = decode_refresh_token(token)
        assert payload["sub"] == "user123"
        assert payload["role"] == "patient"
        assert payload["type"] == "refresh"
        assert payload["sid"] == "session1"
        assert payload["jti"] == jti
        assert "exp" in payload

    def test_refresh_token_jti_is_uuid(self):
        _, jti, _ = create_refresh_token(subject="user123", role="patient", sid="s1")
        # UUID format: 8-4-4-4-12
        assert len(jti) == 36
        assert jti.count("-") == 4

    def test_refresh_token_expires_at_matches(self):
        _, _, expires_at = create_refresh_token(
            subject="user123", role="patient", sid="s1", expires_days=30
        )
        expected = datetime.now(timezone.utc) + timedelta(days=30)
        diff = abs((expires_at - expected).total_seconds())
        assert diff < 5  # Within 5 seconds

    def test_refresh_token_default_30_days(self):
        _, _, expires_at = create_refresh_token(subject="user123", role="patient", sid="s1")
        expected = datetime.now(timezone.utc) + timedelta(days=30)
        diff = abs((expires_at - expected).total_seconds())
        assert diff < 5

    def test_each_refresh_token_has_unique_jti(self):
        _, jti1, _ = create_refresh_token(subject="user123", role="patient", sid="s1")
        _, jti2, _ = create_refresh_token(subject="user123", role="patient", sid="s1")
        assert jti1 != jti2


# ===========================================================================
# TOKEN VERIFICATION — FAILURE CASES
# ===========================================================================


class TestTokenVerificationFailures:
    """Test that invalid tokens are properly rejected."""

    def test_expired_token_raises_401(self):
        from fastapi import HTTPException

        token = create_access_token(
            subject="user123",
            role="patient",
            expires_delta=timedelta(seconds=-1),  # Already expired
        )
        with pytest.raises(HTTPException) as exc_info:
            decode_token(token)
        assert exc_info.value.status_code == 401

    def test_invalid_signature_raises_401(self):
        from fastapi import HTTPException

        # Create token with different secret
        payload = {
            "sub": "user123",
            "role": "patient",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        }
        bad_token = pyjwt.encode(
            payload, "wrong-secret-key-that-is-at-least-32-characters-long", algorithm="HS256"
        )
        with pytest.raises(HTTPException) as exc_info:
            decode_token(bad_token)
        assert exc_info.value.status_code == 401

    def test_malformed_token_raises_401(self):
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            decode_token("this.is.not.a.valid.token")
        assert exc_info.value.status_code == 401

    def test_empty_token_raises_401(self):
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            decode_token("")
        assert exc_info.value.status_code == 401

    def test_refresh_token_decoded_as_access_raises_401(self):
        """Refresh token should not be accepted by decode_refresh_token if type is wrong."""
        from fastapi import HTTPException

        # Create an access token (no "type" field)
        access_token = create_access_token(subject="user123", role="patient")
        with pytest.raises(HTTPException) as exc_info:
            decode_refresh_token(access_token)
        assert exc_info.value.status_code == 401

    def test_decode_refresh_token_with_invalid_token_raises_401(self):
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            decode_refresh_token("invalid.token.here")
        assert exc_info.value.status_code == 401


# ===========================================================================
# TOKEN ROLE CLAIMS
# ===========================================================================


class TestTokenRoleClaims:
    """Test that role claims are correctly embedded in tokens."""

    def test_patient_role_token(self):
        token = create_access_token(subject="p1", role="patient")
        payload = decode_token(token)
        assert payload["role"] == "patient"

    def test_doctor_role_token(self):
        token = create_access_token(subject="d1", role="doctor", is_verified=True)
        payload = decode_token(token)
        assert payload["role"] == "doctor"
        assert payload["is_verified"] is True

    def test_admin_role_token(self):
        token = create_access_token(subject="a1", role="admin")
        payload = decode_token(token)
        assert payload["role"] == "admin"

    def test_clinic_id_in_token(self):
        token = create_access_token(subject="d1", role="doctor", current_clinic_id=7)
        payload = decode_token(token)
        assert payload["current_clinic_id"] == 7


# ===========================================================================
# OTP SERVICE (IN-MEMORY FALLBACK — no DB required)
# ===========================================================================


class TestOTPService:
    """Test OTP generation and verification using in-memory fallback.

    The OTP service falls back to in-memory storage when DB is unavailable,
    which is exactly the mode we test here (no DB in unit tests).
    """

    def test_generate_otp_returns_6_digits(self):
        from app.core.otp_service import OTPService

        svc = OTPService()
        code = svc.generate_otp()
        assert len(code) == 6
        assert code.isdigit()

    def test_generate_otp_different_each_time(self):
        from app.core.otp_service import OTPService

        svc = OTPService()
        codes = {svc.generate_otp() for _ in range(100)}
        # With 6 digits, 100 calls should produce multiple unique codes
        assert len(codes) > 1

    def test_store_and_verify_otp_success(self):
        from app.core.otp_service import OTPService

        svc = OTPService()
        phone = "+998901234567"
        code = svc.generate_otp()
        svc.store_otp(phone, code)
        success, msg = svc.verify_otp(phone, code)
        assert success is True

    def test_verify_otp_wrong_code_fails(self):
        from app.core.otp_service import OTPService

        svc = OTPService()
        phone = "+998901234567"
        svc.store_otp(phone, "123456")
        success, msg = svc.verify_otp(phone, "654321")
        assert success is False
        assert "Invalid" in msg

    def test_verify_otp_not_found_fails(self):
        from app.core.otp_service import OTPService

        svc = OTPService()
        success, msg = svc.verify_otp("+998999999999", "123456")
        assert success is False
        assert "not found" in msg.lower()

    def test_otp_single_use_cannot_reuse(self):
        from app.core.otp_service import OTPService

        svc = OTPService()
        phone = "+998901234567"
        code = svc.generate_otp()
        svc.store_otp(phone, code)
        # First verification should succeed
        success1, _ = svc.verify_otp(phone, code)
        assert success1 is True
        # Second verification should fail (OTP consumed)
        success2, msg = svc.verify_otp(phone, code)
        assert success2 is False

    def test_otp_max_attempts_exceeded(self):
        from app.core.otp_service import OTPService

        svc = OTPService()
        phone = "+998901111111"
        svc.store_otp(phone, "123456")
        # Exhaust attempts with wrong codes
        for _ in range(svc.MAX_ATTEMPTS):
            svc.verify_otp(phone, "000001")
        success, msg = svc.verify_otp(phone, "123456")
        assert success is False
        assert "too many" in msg.lower() or "not found" in msg.lower()

    def test_clean_phone_normalizes_format(self):
        from app.core.otp_service import OTPService

        svc = OTPService()
        assert svc.clean_phone("+998 90 123 45 67") == "998901234567"
        assert svc.clean_phone("998901234567") == "998901234567"
        assert svc.clean_phone("+998-90-123-45-67") == "998901234567"

    def test_clean_phone_adds_country_code_if_missing(self):
        from app.core.otp_service import OTPService

        svc = OTPService()
        assert svc.clean_phone("901234567") == "998901234567"

    def test_dev_bypass_otp_accepted_in_test_env(self, monkeypatch):
        """In a test environment that OPTED IN, '000000' is accepted.

        The environment name alone is no longer enough (staging runs
        ENVIRONMENT=development): OTP_DEV_BYPASS_ENABLED must be set too. See
        tests/unit/test_otp_dev_bypass_is_explicit.py for the refusals.
        """
        from app.core import config
        from app.core.otp_service import OTPService

        monkeypatch.setenv("ENVIRONMENT", "test")
        monkeypatch.setenv("DEPLOYMENT_CLASS", "test")  # S1: the class decides, not the label
        monkeypatch.setattr(config.settings, "OTP_DEV_BYPASS_ENABLED", True, raising=False)
        svc = OTPService()
        phone = "+998901234567"
        svc.store_otp(phone, "123456")  # Store real OTP
        success, msg = svc.verify_otp(phone, "000000")  # Use bypass
        assert success is True

    def test_otp_hash_is_not_plaintext(self):
        """OTP should be stored hashed, not as plaintext."""
        from app.core.otp_service import OTPService

        svc = OTPService()
        phone = "998901234567"
        code = "123456"
        hashed = svc._hash_otp(code, phone)
        assert hashed != code
        assert len(hashed) == 64  # SHA256 hex digest

    def test_verify_otp_accepts_leading_zero_code_when_client_drops_zero(self):
        from app.core.otp_service import OTPService

        svc = OTPService()
        phone = "+998901234567"
        # Typical mobile issue: OTP starts with 0 and UI posts numeric value.
        svc.store_otp(phone, "012345")

        success, msg = svc.verify_otp(phone, "12345")

        assert success is True
        assert msg == "OK"

    def test_verify_otp_accepts_legacy_plaintext_db_record(self, monkeypatch):
        from app.core.otp_service import OTPService

        class _FakeQuery:
            def __init__(self, record):
                self.record = record

            def filter(self, *args, **kwargs):
                return self

            def order_by(self, *args, **kwargs):
                return self

            def first(self):
                return self.record

        class _FakeDB:
            def __init__(self, record):
                self.record = record
                self.commits = 0

            def query(self, _model):
                return _FakeQuery(self.record)

            def commit(self):
                self.commits += 1

            def close(self):
                return None

        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("DEPLOYMENT_CLASS", "production")  # S1: the class decides, not the label
        svc = OTPService()
        phone = "+998901234567"
        cleaned = svc.clean_phone(phone)
        otp = "123456"
        record = MagicMock(
            phone=cleaned,
            used=False,
            attempts=0,
            code=otp,  # legacy plaintext row
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=1)),
        )
        fake_db = _FakeDB(record)
        monkeypatch.setattr(svc, "_get_db", lambda: fake_db)

        success, msg = svc.verify_otp(phone, otp)

        assert success is True
        assert msg == "OK"
        assert record.used is True
        assert fake_db.commits == 1

    def test_store_otp_raises_when_db_unavailable_in_production(self, monkeypatch):
        from app.core.otp_service import OTPService

        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("DEPLOYMENT_CLASS", "production")  # S1: the class decides, not the label
        svc = OTPService()
        monkeypatch.setattr(svc, "_get_db", lambda: None)

        with pytest.raises(RuntimeError, match="OTP storage unavailable"):
            svc.store_otp("+998901234567", "151451")

    def test_verify_otp_returns_service_unavailable_when_db_unavailable_in_production(
        self, monkeypatch
    ):
        from app.core.otp_service import OTPService

        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("DEPLOYMENT_CLASS", "production")  # S1: the class decides, not the label
        svc = OTPService()
        monkeypatch.setattr(svc, "_get_db", lambda: None)

        success, msg = svc.verify_otp("+998901234567", "151451")

        assert success is False
        assert "temporarily unavailable" in msg.lower()

    def test_verify_otp_db_naive_expiry_timestamp_succeeds(self, monkeypatch):
        """SQLite can return naive datetimes; verification should still work."""
        from app.core.otp_service import OTPService

        class _FakeQuery:
            def __init__(self, record):
                self.record = record

            def filter(self, *args, **kwargs):
                return self

            def order_by(self, *args, **kwargs):
                return self

            def first(self):
                return self.record

        class _FakeDB:
            def __init__(self, record):
                self.record = record
                self.commits = 0

            def query(self, _model):
                return _FakeQuery(self.record)

            def commit(self):
                self.commits += 1

            def close(self):
                return None

        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("DEPLOYMENT_CLASS", "production")  # S1: the class decides, not the label
        svc = OTPService()
        phone = "+998901234567"
        cleaned = svc.clean_phone(phone)
        otp = "246810"
        record = MagicMock(
            phone=cleaned,
            used=False,
            attempts=0,
            code=svc._hash_otp(otp, cleaned),
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=1)).replace(
                tzinfo=None
            ),  # naive on purpose
        )
        fake_db = _FakeDB(record)
        monkeypatch.setattr(svc, "_get_db", lambda: fake_db)

        success, msg = svc.verify_otp(phone, otp)

        assert success is True
        assert msg == "OK"
        assert record.used is True
        assert fake_db.commits == 1


# ===========================================================================
# SETTINGS VALIDATION
# ===========================================================================


class TestSecuritySettings:
    """Test that security-related settings are configured correctly."""

    def test_algorithm_is_set(self):
        assert settings.ALGORITHM in ("HS256", "HS384", "HS512")

    def test_access_token_expire_minutes_is_positive(self):
        assert settings.ACCESS_TOKEN_EXPIRE_MINUTES > 0

    def test_secret_key_is_set_in_test(self):
        assert len(settings.SECRET_KEY) > 0
