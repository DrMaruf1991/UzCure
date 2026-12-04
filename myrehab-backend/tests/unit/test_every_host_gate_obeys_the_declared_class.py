"""S1 (host): every host security gate obeys the declared DEPLOYMENT_CLASS; the ENVIRONMENT label decides nothing.

Staging 2026-10-11 (staging-probes/S1-host-gates/before.txt): myrehab-staging-api-1 runs ENVIRONMENT=development
with no DEPLOYMENT_CLASS, and api-staging grants credentialed CORS to http://localhost:3000. Twenty host reads of the
label (tests/architecture/test_no_environment_label_gates.py) kept a development branch: OTP echo/bypass/in-memory
store, rate limits off, unscanned uploads accepted, debug and docs, the mobile shared-limiter requirement, seeded
known-password accounts, the destructive-script guard. Each now reads app.core.deployment_class only: staging and
production behave identically and strictly, a declared local/test process is relaxed, and the label is ignored.

The demo sign-in stays: the passwordless workspace button is governed by WORKSPACE_ACCESS_ENABLED (explicit,
default off) and is unchanged; the seven demo accounts are seeded on staging only on the explicit SEED_TEST_USERS
opt-in and never on production.
"""

from __future__ import annotations

import pytest

REAL = ("staging", "production")
RELAXED = ("local", "test")


@pytest.fixture
def declare(monkeypatch):
    def _declare(klass: str) -> None:
        monkeypatch.setenv("DEPLOYMENT_CLASS", klass)
        # The label staging actually runs with; it must change nothing.
        monkeypatch.setenv("ENVIRONMENT", "development")
    return _declare


@pytest.mark.parametrize("klass", REAL + RELAXED)
def test_otp_echo_bypass_and_memory_store_follow_the_class(declare, monkeypatch, klass):
    from app.api.endpoints import auth
    from app.core.otp_service import OTPService

    declare(klass)
    monkeypatch.delenv("SMS_ENABLED", raising=False)
    monkeypatch.setattr(auth.settings, "OTP_ECHO_ENABLED", True)
    monkeypatch.setattr(auth.settings, "OTP_DEV_BYPASS_ENABLED", True, raising=False)
    from app.core import config

    monkeypatch.setattr(config.settings, "OTP_DEV_BYPASS_ENABLED", True, raising=False)
    real = klass in REAL
    assert auth._should_echo_otp_in_response() is (not real)
    assert OTPService._dev_bypass_allowed() is (not real)
    assert OTPService._allow_memory_fallback() is (not real)


@pytest.mark.parametrize("klass", REAL + RELAXED)
def test_rate_limits_follow_the_class(declare, monkeypatch, klass):
    from app.core import rate_limit, rate_middleware

    declare(klass)
    for name in ("RATE_LIMIT_ENABLED", "DISABLE_RATE_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    real = klass in REAL
    assert rate_limit._rate_limit_enabled() is real
    assert rate_middleware._rate_limit_disabled() is (not real)


@pytest.mark.parametrize("klass", REAL + RELAXED)
def test_unscanned_uploads_and_shared_limiter_follow_the_class(declare, monkeypatch, klass):
    from app.bootstrap import mobile_health
    from app.core import malware_scan

    import asyncio

    from app.core import config

    declare(klass)
    monkeypatch.setattr(config.settings, "ALLOW_UNSCANNED_UPLOADS", None, raising=False)
    monkeypatch.setattr(config.settings, "CLAMD_ENABLED", False, raising=False)
    monkeypatch.setattr(malware_scan, "_load_hash_blacklist", lambda: set())
    monkeypatch.setattr(malware_scan, "_check_hash_blacklist", lambda data: None)
    result = asyncio.new_event_loop().run_until_complete(malware_scan.scan_bytes(b"plain upload"))
    real = klass in REAL
    assert (result.verdict == "clean_unscanned") is (not real), result
    monkeypatch.setattr(mobile_health, "rate_limiter_condition", lambda: {"store": {"healthy": True}})
    assert mobile_health._shared_rate_limit_condition()["required"] is real


@pytest.mark.parametrize(
    ("klass", "flag", "seeds"),
    [
        ("production", "true", False),
        ("production", "", False),
        ("staging", "", False),
        ("staging", "false", False),
        ("staging", "true", True),
        ("local", "", True),
        ("test", "", True),
        ("test", "false", False),
    ],
)
def test_demo_accounts_are_seeded_only_where_the_class_allows(declare, monkeypatch, klass, flag, seeds):
    from app.seeds import seed_test_users

    declare(klass)
    monkeypatch.setenv("SEED_TEST_USERS", flag)
    assert seed_test_users._enabled() is seeds


@pytest.mark.parametrize("klass", REAL + RELAXED)
def test_the_destructive_guard_reads_the_class(declare, klass):
    from app.core import destructive_guard

    declare(klass)
    assert destructive_guard.current_environment() == klass


def test_an_undeclared_destructive_script_is_treated_as_production(monkeypatch):
    from app.core import destructive_guard

    monkeypatch.delenv("DEPLOYMENT_CLASS", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert destructive_guard.current_environment() == "production"


@pytest.mark.parametrize("klass", REAL)
def test_the_demo_doctor_button_works_on_a_real_class_when_enabled(declare, monkeypatch, klass):
    """WORKSPACE_ACCESS_ENABLED (explicit, default off) governs the passwordless demo button; the
    class change does not remove it from staging."""
    from app.api.endpoints import auth
    from app.models.user import User
    from app.schemas.auth import WorkspaceAccessRequest
    from tests.api.test_auth_login import _FakeDB, _fake_clinic, _fake_request, _fake_response

    declare(klass)
    doctor = User(id=11, phone="+998900000011", role="doctor", is_active=True, hashed_password="unused")
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_ENABLED", True)
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_DOCTOR_PHONE", "+998900000011")
    monkeypatch.setattr(auth, "_resolve_login_clinic", lambda db, user, requested: requested)
    monkeypatch.setattr(auth, "_build_auth_context", lambda db, user, clinic: {"has_access": True})
    monkeypatch.setattr(auth, "_build_token_response", lambda *a, **k: {
        "access_token": "t", "refresh_token": "r", "token_type": "bearer", "expires_in": 1800,
        "user_id": doctor.id, "role": doctor.role, "current_clinic_id": 1, "phone_verified": True,
    })
    answer = auth.workspace_access.__wrapped__(
        request=_fake_request(), response=_fake_response(), payload=WorkspaceAccessRequest(role="doctor"),
        db=_FakeDB(query_results={User: doctor}), clinic=_fake_clinic(),
    )
    assert answer["role"] == "doctor" and "access_token" not in answer


def test_the_demo_doctor_button_is_closed_by_default(declare, monkeypatch):
    from fastapi import HTTPException

    from app.api.endpoints import auth
    from app.schemas.auth import WorkspaceAccessRequest
    from tests.api.test_auth_login import _FakeDB, _fake_clinic, _fake_request, _fake_response

    declare("production")
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_ENABLED", False)
    with pytest.raises(HTTPException) as refused:
        auth.workspace_access.__wrapped__(
            request=_fake_request(), response=_fake_response(), payload=WorkspaceAccessRequest(role="doctor"),
            db=_FakeDB(query_results={}), clinic=_fake_clinic(),
        )
    assert refused.value.status_code == 404
