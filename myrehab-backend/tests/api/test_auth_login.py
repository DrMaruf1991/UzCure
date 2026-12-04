"""
Auth endpoint tests (network-free).
Uses direct endpoint function calls with mocked external services.
"""

import os
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

os.environ.setdefault("SMS_ASYNC_ENABLED", "false")

from app.api.endpoints import auth
from app.core.exception_handler import AppException
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.pending_registration import PendingRegistration
from app.models.sms_job import SMSJob
from app.models.user import User
from app.models.user_session import UserSession
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    WorkspaceAccessRequest,
    RefreshTokenRequest,
    RegisterRequest,
    RegisterVerifyRequest,
    ResendOTPRequest,
)


@pytest.fixture(autouse=True)
def _disable_async_sms_by_default(monkeypatch):
    monkeypatch.setattr(auth.settings, "SMS_ASYNC_ENABLED", False)


@pytest.fixture(autouse=True)
def _stub_threadpool(monkeypatch):
    async def _direct(func, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(auth, "run_in_threadpool", _direct)


class _FakeQuery:
    def populate_existing(self):
        return self

    def __init__(self, result=None, db=None, model=None):
        self._result = result
        self._db = db
        self._model = model

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def offset(self, *args, **kwargs):
        return self

    def with_for_update(self, *args, **kwargs):
        return self

    def first(self):
        if isinstance(self._result, list):
            return self._result[0] if self._result else None
        return self._result

    def update(self, values, synchronize_session=False):
        if self._db is not None:
            self._db.updated.append((self._model, values, synchronize_session))
        return 1

    def all(self):
        if isinstance(self._result, list):
            return self._result
        if self._result is None:
            return []
        return [self._result]


class _FakeDB:
    def __init__(self, query_results=None):
        self.query_results = query_results or {}
        self.added = []
        self.updated = []
        self.did_commit = False
        self.commit_count = 0
        self.did_flush = False

    def query(self, model):
        return _FakeQuery(self.query_results.get(model), db=self, model=model)

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        self.did_flush = True
        for idx, obj in enumerate(self.added, start=1):
            if getattr(obj, "id", None) is None:
                setattr(obj, "id", idx)

    def commit(self):
        self.did_commit = True
        self.commit_count += 1

    def refresh(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = 1


def _fake_clinic():
    return SimpleNamespace(id=1, name="Default Clinic", slug="default", is_active=True)


def _fake_request(host: str = "127.0.0.1", cookies: dict | None = None):
    return SimpleNamespace(
        url=SimpleNamespace(hostname=host),
        client=SimpleNamespace(host=host),
        headers={"user-agent": "pytest-agent"},
        cookies=cookies or {},
    )


def _fake_response():
    """Mock Response object for cookie testing."""
    cookies = {}

    def set_cookie(key, value, **kwargs):
        cookies[key] = {"value": value, **kwargs}

    def delete_cookie(key, **kwargs):
        cookies[key] = {"deleted": True, **kwargs}

    response = SimpleNamespace(
        cookies=cookies,
        set_cookie=set_cookie,
        delete_cookie=delete_cookie,
    )
    return response


def test_token_response_exposes_the_same_csrf_token_set_on_the_api_cookie(monkeypatch):
    user = User(id=21, phone="+998900000021", role="patient", is_active=True)
    user.phone_verified = True
    clinic = _fake_clinic()
    db = _FakeDB()
    response = _fake_response()

    monkeypatch.setattr(auth, "create_access_token", lambda **kwargs: "access-token")
    monkeypatch.setattr(
        auth,
        "create_refresh_token",
        lambda **kwargs: (
            "refresh-token",
            "refresh-jti",
            datetime.now(timezone.utc) + timedelta(days=1),
        ),
    )
    monkeypatch.setattr(auth.settings, "ACCESS_TOKEN_EXPIRE_MINUTES", 1440)

    payload = auth._build_token_response(
        db=db,
        request=_fake_request(),
        response=response,
        user=user,
        clinic=clinic,
        access_context={"has_access": True},
        device_label="web",
    )

    csrf_cookie = response.cookies[auth.settings.CSRF_COOKIE_NAME]["value"]
    assert payload["csrf_token"] == csrf_cookie
    assert payload["csrf_token"]
    assert payload["expires_in"] == 86_400


def test_auth_openapi_contains_expected_routes():
    paths = auth.router.routes
    path_map = {(route.path, tuple(sorted(route.methods or []))) for route in paths}

    expected = {
        ("/login", ("POST",)),
        ("/workspace-access", ("POST",)),
        ("/register", ("POST",)),
        ("/register/verify", ("POST",)),
        ("/otp/resend", ("POST",)),
        ("/password/forgot", ("POST",)),
        ("/password/verify", ("POST",)),
        ("/password/reset", ("POST",)),
        ("/refresh", ("POST",)),
        ("/session-context", ("GET",)),
        ("/me", ("GET",)),
    }
    for path, methods in expected:
        assert (path, methods) in path_map


def test_login_returns_401_for_unknown_user():
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})
    payload = LoginRequest(phone="+998901234567", password="secret123")
    db = _FakeDB(query_results={User: None})

    with pytest.raises(HTTPException) as exc:
        auth.login.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 401


def test_otp_code_hidden_when_sms_enabled(monkeypatch):
    monkeypatch.setenv("SMS_ENABLED", "true")

    response = auth._build_otp_sent_response(message="OTP sent", method="sms", code="123456")
    assert "otp_code" not in response


def test_otp_code_not_returned_when_missing_even_if_echo_allowed(monkeypatch):
    monkeypatch.setattr(auth.settings, "OTP_ECHO_ENABLED", True)
    monkeypatch.setattr(auth.settings, "ENVIRONMENT", "development")
    response = auth._build_otp_sent_response(message="OTP sent", method="sms", code=None)
    assert "otp_code" not in response


@pytest.mark.asyncio
async def test_resend_otp_password_reset_uses_mocked_otp_provider(monkeypatch):
    request = SimpleNamespace()
    payload = ResendOTPRequest(flow="password_reset", phone="+998901234567")
    db = _FakeDB(
        query_results={User: User(id=1, phone="+998901234567", role="patient", is_active=True)}
    )
    monkeypatch.setattr(auth.settings, "OTP_ECHO_ENABLED", True)
    monkeypatch.setattr(auth.settings, "ENVIRONMENT", "development")

    store_calls = []

    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "123456")
    monkeypatch.setattr(
        auth.otp_service, "store_otp", lambda phone, code: store_calls.append((phone, code))
    )

    async def _mock_send_sms(phone, otp):
        return {"success": True, "provider": "mock"}

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _mock_send_sms)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _mock_send_sms)

    response = await auth.resend_otp.__wrapped__(request=request, payload=payload, db=db)
    assert response["status"] == "sent"
    assert response["method"] == "sms"
    assert response["otp_code"] == "123456"
    assert store_calls == [("+998901234567", "123456")]


@pytest.mark.asyncio
async def test_resend_otp_password_reset_hides_otp_code_when_sms_enabled(monkeypatch):
    request = SimpleNamespace()
    payload = ResendOTPRequest(flow="password_reset", phone="+998901234567")
    db = _FakeDB(
        query_results={User: User(id=2, phone="+998901234567", role="patient", is_active=True)}
    )
    monkeypatch.setenv("SMS_ENABLED", "true")

    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "123456")
    monkeypatch.setattr(auth.otp_service, "store_otp", lambda phone, code: None)

    async def _mock_send_sms(phone, otp):
        return {"success": True, "provider": "mock"}

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _mock_send_sms)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _mock_send_sms)

    response = await auth.resend_otp.__wrapped__(request=request, payload=payload, db=db)
    assert response["status"] == "sent"
    assert response["method"] == "sms"
    assert "otp_code" not in response


@pytest.mark.asyncio
async def test_resend_otp_register_reissues_code_for_pending_registration(monkeypatch):
    request = SimpleNamespace()
    pending = PendingRegistration(
        id="reg-12345678",
        phone="+998901234567",
        role="patient",
        full_name="Demo User",
        password_hash="hashed",
        otp_hash="old-hash",
        otp_expires_at=auth.datetime.now(auth.timezone.utc),
        attempts=2,
        is_verified=False,
    )
    db = _FakeDB(query_results={PendingRegistration: pending})
    payload = ResendOTPRequest(flow="register", registration_id="reg-12345678")

    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "987654")
    monkeypatch.setattr(auth.settings, "OTP_ECHO_ENABLED", True)
    monkeypatch.setattr(auth.settings, "ENVIRONMENT", "development")

    async def _mock_send_sms(phone, otp):
        assert phone == "+998901234567"
        assert otp == "987654"
        return {"success": True, "provider": "mock"}

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _mock_send_sms)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _mock_send_sms)

    response = await auth.resend_otp.__wrapped__(request=request, payload=payload, db=db)

    assert response["status"] == "sent"
    assert response["method"] == "sms"
    assert response["otp_code"] == "987654"
    assert pending.attempts == 0
    assert db.did_commit is True


@pytest.mark.asyncio
async def test_register_returns_otp_sent_with_mocked_sms(monkeypatch):
    request = SimpleNamespace()
    db = _FakeDB(query_results={User: None, PendingRegistration: None})
    payload = RegisterRequest(
        phone="+998901234567",
        password="NewUser123",
        confirm_password="NewUser123",
        full_name="Test User",
        role="patient",
    )

    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "123456")
    monkeypatch.setenv("SMS_ENABLED", "true")

    async def _mock_send_sms(phone, otp):
        assert phone == "+998901234567"
        assert otp == "123456"
        return {"success": True, "provider": "mock"}

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _mock_send_sms)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _mock_send_sms)
    monkeypatch.setattr(auth.settings, "SMS_ASYNC_ENABLED", False)

    response = await auth.register.__wrapped__(request=request, payload=payload, db=db)

    assert response["status"] == "otp_sent"
    assert "registration_id" in response
    assert "otp_code" not in response
    assert db.did_commit is True
    assert any(isinstance(obj, PendingRegistration) for obj in db.added)


@pytest.mark.asyncio
async def test_register_returns_503_when_sms_delivery_fails(monkeypatch):
    request = SimpleNamespace()
    db = _FakeDB(query_results={User: None, PendingRegistration: None})
    payload = RegisterRequest(
        phone="+998901234567",
        password="NewUser123",
        confirm_password="NewUser123",
        full_name="Test User",
        role="patient",
    )

    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "654321")

    async def _mock_send_sms(phone, otp):
        return {"success": False, "provider": "mock"}

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _mock_send_sms)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _mock_send_sms)
    monkeypatch.setattr(auth.settings, "SMS_ASYNC_ENABLED", False)

    with pytest.raises(HTTPException) as exc:
        await auth.register.__wrapped__(request=request, payload=payload, db=db)

    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_forgot_password_unknown_user_does_not_return_otp_code(monkeypatch):
    request = SimpleNamespace()
    payload = auth.ForgotPasswordRequest(phone="+998901234567")
    db = _FakeDB(query_results={User: None})
    monkeypatch.setenv("SMS_ENABLED", "false")
    monkeypatch.setenv("ENVIRONMENT", "development")

    response = await auth.forgot_password.__wrapped__(request=request, payload=payload, db=db)
    assert response["status"] == "sent"
    assert response["message"] == auth.FORGOT_PASSWORD_GENERIC_MESSAGE
    assert response["method"] == "sms"
    assert "otp_code" not in response


@pytest.mark.asyncio
async def test_forgot_password_existing_user_keeps_generic_message(monkeypatch):
    request = SimpleNamespace()
    payload = auth.ForgotPasswordRequest(phone="90 123 45 67")
    db = _FakeDB(
        query_results={User: User(id=11, phone="+998901234567", role="patient", is_active=True)}
    )

    store_calls = []
    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "444111")
    monkeypatch.setattr(
        auth.otp_service, "store_otp", lambda phone, code: store_calls.append((phone, code))
    )

    async def _mock_send_sms(phone, otp):
        return {"success": True, "provider": "mock"}

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _mock_send_sms)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _mock_send_sms)
    monkeypatch.setenv("SMS_ENABLED", "true")
    monkeypatch.setattr(auth.settings, "SMS_ASYNC_ENABLED", False)

    response = await auth.forgot_password.__wrapped__(request=request, payload=payload, db=db)
    assert response["status"] == "sent"
    assert response["message"] == auth.FORGOT_PASSWORD_GENERIC_MESSAGE
    assert response["method"] == "sms"
    assert store_calls == [("+998901234567", "444111")]
    assert "otp_code" not in response


@pytest.mark.asyncio
async def test_forgot_password_returns_503_when_otp_storage_unavailable(monkeypatch):
    request = SimpleNamespace()
    payload = auth.ForgotPasswordRequest(phone="+998901234567")
    db = _FakeDB(
        query_results={User: User(id=11, phone="+998901234567", role="patient", is_active=True)}
    )

    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "151451")

    def _raise_store_error(phone, code):
        raise RuntimeError("OTP storage unavailable")

    monkeypatch.setattr(auth.otp_service, "store_otp", _raise_store_error)
    monkeypatch.setattr(auth.settings, "SMS_ASYNC_ENABLED", False)

    with pytest.raises(HTTPException) as exc:
        await auth.forgot_password.__wrapped__(request=request, payload=payload, db=db)

    assert exc.value.status_code == 503
    assert exc.value.detail == "OTP service unavailable"


@pytest.mark.asyncio
async def test_register_async_sms_creates_outbox_job_without_direct_send(monkeypatch):
    request = SimpleNamespace()
    db = _FakeDB(query_results={User: None, PendingRegistration: None, SMSJob: None})
    payload = RegisterRequest(
        phone="+998901234567",
        password="NewUser123",
        confirm_password="NewUser123",
        full_name="Test User",
        role="patient",
    )

    monkeypatch.setattr(auth.settings, "SMS_ASYNC_ENABLED", True)
    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "123456")
    monkeypatch.setattr(auth, "queue_sms_after_commit", lambda job_id: None)

    async def _should_not_be_called(phone, otp):
        raise AssertionError("Direct SMS send should not be called in async mode")

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _should_not_be_called)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _should_not_be_called)

    response = await auth.register.__wrapped__(request=request, payload=payload, db=db)
    assert response["status"] == "otp_sent"
    assert db.did_commit is True
    assert any(isinstance(obj, SMSJob) for obj in db.added)


def test_verify_password_reset_otp_rejects_unknown_user_with_generic_error(monkeypatch):
    request = SimpleNamespace()
    payload = SimpleNamespace(phone="+998901234567", otp="123456")
    db = _FakeDB(query_results={User: None})

    monkeypatch.setattr(auth.otp_service, "verify_otp", lambda phone, otp: (True, "OK"))

    verify_endpoint = getattr(auth, "verify_password_reset_otp", None)
    assert callable(verify_endpoint), "password-reset OTP verification endpoint is missing"
    with pytest.raises(HTTPException) as exc:
        verify_endpoint.__wrapped__(request=request, payload=payload, db=db)

    assert exc.value.status_code == 400
    assert exc.value.detail == auth.RESET_PASSWORD_INVALID_OTP_MESSAGE


def test_verify_password_reset_otp_issues_hashed_single_use_proof(monkeypatch):
    request = SimpleNamespace()
    payload = SimpleNamespace(phone="(90)123-45-67", otp="123456")
    user = User(id=42, phone="+998901234567", role="patient", is_active=True)
    token_model = getattr(auth, "PasswordResetToken", None)
    assert token_model is not None, "password-reset proof model is missing"
    db = _FakeDB(query_results={User: user, token_model: None})

    calls = []
    monkeypatch.setattr(
        auth.otp_service,
        "verify_otp",
        lambda phone, otp: (calls.append((phone, otp)) or True, "OK"),
    )
    monkeypatch.setattr(auth.secrets, "token_urlsafe", lambda _size: "raw-reset-proof")

    response = auth.verify_password_reset_otp.__wrapped__(request=request, payload=payload, db=db)

    assert response == {
        "status": "verified",
        "reset_token": "raw-reset-proof",
        "expires_in": 600,
    }
    assert calls == [("+998901234567", "123456")]
    issued = next(item for item in db.added if isinstance(item, token_model))
    assert issued.user_id == 42
    assert issued.token_hash == auth.sha256_hex("raw-reset-proof")
    assert issued.token_hash != "raw-reset-proof"
    assert issued.used_at is None
    assert 595 <= (issued.expires_at - datetime.now(timezone.utc)).total_seconds() <= 600
    invalidations = [item for item in db.updated if item[0] is token_model]
    assert len(invalidations) == 1
    assert db.did_commit is True


def test_reset_password_updates_hash_and_revokes_sessions(monkeypatch):
    request = SimpleNamespace()
    payload = SimpleNamespace(
        reset_token="raw-reset-proof",
        new_password="NewPass123",
        confirm_new_password="NewPass123",
    )
    user = User(
        id=42,
        phone="+998901234567",
        role="patient",
        is_active=True,
        hashed_password="old-hash",
        refresh_token_hash="old-refresh-hash",
        refresh_token_jti="old-jti",
        refresh_token_expires_at="2099-01-01T00:00:00+00:00",
    )
    token_model = getattr(auth, "PasswordResetToken", None)
    assert token_model is not None, "password-reset proof model is missing"
    proof = SimpleNamespace(
        user_id=42,
        used_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
    )
    db = _FakeDB(query_results={token_model: proof, User: user})
    monkeypatch.setattr(auth, "get_password_hash", lambda raw: f"hashed::{raw}")

    response = auth.reset_password.__wrapped__(request=request, payload=payload, db=db)

    assert response == {"status": "ok", "message": "Password reset successful"}
    assert proof.used_at is not None
    assert user.hashed_password == "hashed::NewPass123"
    assert user.refresh_token_hash is None
    assert user.refresh_token_jti is None
    assert user.refresh_token_expires_at is None
    assert db.did_commit is True

    session_updates = [item for item in db.updated if item[0] is UserSession]
    assert len(session_updates) == 1
    _model, values, sync_flag = session_updates[0]
    assert values[UserSession.is_active] is False
    assert values[UserSession.revoked_at] is not None
    assert sync_flag is False


def test_reset_password_proof_can_only_be_used_once(monkeypatch):
    request = SimpleNamespace()
    payload = SimpleNamespace(
        reset_token="single-use-reset-proof",
        new_password="NewPass123",
        confirm_new_password="NewPass123",
    )
    user = User(id=42, phone="+998901234567", role="patient", is_active=True)
    token_model = getattr(auth, "PasswordResetToken", None)
    assert token_model is not None, "password-reset proof model is missing"
    proof = SimpleNamespace(
        user_id=42,
        used_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
    )
    db = _FakeDB(query_results={token_model: proof, User: user})
    monkeypatch.setattr(auth, "get_password_hash", lambda raw: f"hashed::{raw}")

    first = auth.reset_password.__wrapped__(request=request, payload=payload, db=db)

    assert first["status"] == "ok"
    with pytest.raises(HTTPException) as exc:
        auth.reset_password.__wrapped__(request=request, payload=payload, db=db)
    assert exc.value.status_code == 400
    assert exc.value.detail == auth.RESET_PASSWORD_INVALID_TOKEN_MESSAGE


def test_login_returns_403_for_inactive_user(monkeypatch):
    request = _fake_request()
    payload = LoginRequest(phone="+998901234567", password="secret123")
    db = _FakeDB(
        query_results={
            User: User(
                id=1, phone="+998901234567", role="patient", is_active=False, hashed_password="hash"
            ),
        }
    )
    monkeypatch.setattr(auth, "verify_password", lambda raw, hashed: True)

    with pytest.raises(HTTPException) as exc:
        auth.login.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 403


def test_login_success_returns_token_response(monkeypatch):
    request = _fake_request()
    payload = LoginRequest(phone="+998901234567", password="secret123")
    user = User(id=7, phone="+998901234567", role="patient", is_active=True, hashed_password="hash")
    db = _FakeDB(query_results={User: user})
    clinic = _fake_clinic()

    monkeypatch.setattr(auth, "verify_password", lambda raw, hashed: True)
    monkeypatch.setattr(auth, "_resolve_login_clinic", lambda db, user, requested: requested)
    monkeypatch.setattr(auth, "_build_auth_context", lambda db, user, clinic: {"has_access": True})
    monkeypatch.setattr(
        auth,
        "_build_token_response",
        lambda request, db, user, clinic, access_context, device_label, response=None: {
            "access_token": "a",
            "refresh_token": "r",
            "token_type": "bearer",
            "expires_in": 1800,
            "user_id": user.id,
            "role": user.role,
            "current_clinic_id": clinic.id,
            "phone_verified": False,
        },
    )

    response = auth.login.__wrapped__(
        request=request, response=_fake_response(), payload=payload, db=db, clinic=clinic
    )
    assert response["access_token"] == "a"
    assert response["user_id"] == 7
    assert response["current_clinic_id"] == 1


def test_workspace_access_is_fail_closed_when_disabled(monkeypatch):
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_ENABLED", False)

    with pytest.raises(HTTPException) as exc:
        auth.workspace_access.__wrapped__(
            request=_fake_request(),
            response=_fake_response(),
            payload=WorkspaceAccessRequest(role="doctor"),
            db=_FakeDB(),
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 404


def test_workspace_access_gp_is_unavailable_without_an_explicit_mapping(monkeypatch):
    """A visible GP entry must never degrade into an internal server error."""
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_ENABLED", True)
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_GP_PHONE", "")

    with pytest.raises(HTTPException) as exc:
        auth.workspace_access.__wrapped__(
            request=_fake_request(),
            response=_fake_response(),
            payload=WorkspaceAccessRequest(role="gp"),
            db=_FakeDB(),
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 503
    assert exc.value.detail == "Workspace access is unavailable"


def test_workspace_access_issues_an_ordinary_working_session(monkeypatch):
    """A reviewer workspace must behave exactly like a password login.

    These seven accounts are opened by clinicians, domain experts and investors
    who have to exercise the real product — generate a rehabilitation plan,
    approve it, chart a visit. The session used to be read-only and
    non-refreshable, which demonstrated a product that could not do any of that
    and signed the reviewer out after ACCESS_TOKEN_EXPIRE_MINUTES.

    Asserted as "does not restrict" rather than "passes False", so the endpoint
    passes the same defaults as every other login and cannot regress by having a
    restriction re-added under a different keyword.
    """
    user = User(
        id=9,
        phone="+998900000001",
        role="clinic_admin",
        is_active=True,
        hashed_password="unused",
    )
    db = _FakeDB(query_results={User: user})
    clinic = _fake_clinic()
    captured = {}

    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_ENABLED", True)
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_CLINIC_ADMIN_PHONE", "+998900000001")
    monkeypatch.setattr(auth, "_resolve_login_clinic", lambda db, user, requested: requested)
    monkeypatch.setattr(auth, "_build_auth_context", lambda db, user, clinic: {"has_access": True})

    def _capture_token_response(*args, **kwargs):
        captured.update(kwargs)
        return {
            "access_token": "workspace-token",
            "refresh_token": "",
            "token_type": "bearer",
            "expires_in": 1800,
            "user_id": user.id,
            "role": user.role,
            "current_clinic_id": clinic.id,
            "phone_verified": True,
            "workspace_read_only": True,
        }

    monkeypatch.setattr(auth, "_build_token_response", _capture_token_response)

    response = auth.workspace_access.__wrapped__(
        request=_fake_request(),
        response=_fake_response(),
        payload=WorkspaceAccessRequest(role="clinic_admin"),
        db=db,
        clinic=clinic,
    )

    assert response["role"] == "clinic_admin"
    # External audit 2026-10-10: the cookie-authenticated workspace session must
    # never echo a bearer credential in the JSON body.
    assert "access_token" not in response and "refresh_token" not in response
    assert set(response) <= set(auth.WorkspaceSessionResponse.model_fields)
    assert captured.get("workspace_read_only", False) is False, (
        "workspace-access must not mint a read-only claim — the middleware would "
        "then 403 every mutation and the reviewer could not use the product"
    )
    assert captured.get("allow_refresh", True) is True, (
        "workspace-access must issue a refreshable session — otherwise the "
        "reviewer is signed out mid-demonstration when the access token expires"
    )


@pytest.mark.parametrize("role", ["patient", "doctor", "clinic_admin", "nurse", "caregiver"])
def test_workspace_does_not_issue_session_for_an_unprovisioned_role(monkeypatch, role):
    user = User(id=99, phone="+998900000099", role=role, is_active=True, hashed_password="unused")
    db = _FakeDB(query_results={User: user})
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_ENABLED", True)
    setting_name, _ = auth._WORKSPACE_ROLE_CONFIG[role]
    monkeypatch.setattr(auth.settings, setting_name, "+998900000099")
    monkeypatch.setattr(auth, "_resolve_login_clinic", lambda db, user, requested: requested)
    monkeypatch.setattr(auth, "_build_auth_context", lambda db, user, clinic: {"has_access": False})
    issued = []
    monkeypatch.setattr(auth, "_build_token_response", lambda *args, **kwargs: issued.append(True) or {})
    with pytest.raises(HTTPException) as error:
        auth.workspace_access.__wrapped__(request=_fake_request(), response=_fake_response(),
            payload=WorkspaceAccessRequest(role=role), db=db, clinic=_fake_clinic())
    assert error.value.status_code == 503
    assert issued == []


def test_workspace_access_gp_session_is_also_unrestricted(monkeypatch):
    user = User(
        id=10,
        phone="+998900000007",
        role="gp",
        is_active=True,
        hashed_password="unused",
    )
    db = _FakeDB(query_results={User: user})
    clinic = _fake_clinic()
    captured = {}

    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_ENABLED", True)
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_GP_PHONE", "+998900000007")
    monkeypatch.setattr(auth, "_resolve_login_clinic", lambda db, user, requested: requested)
    monkeypatch.setattr(auth, "_build_auth_context", lambda db, user, clinic: {"has_access": True})

    def _capture_token_response(*args, **kwargs):
        captured.update(kwargs)
        return {"access_token": "workspace-token", "refresh_token": "", "role": user.role}

    monkeypatch.setattr(auth, "_build_token_response", _capture_token_response)

    response = auth.workspace_access.__wrapped__(
        request=_fake_request(),
        response=_fake_response(),
        payload=WorkspaceAccessRequest(role="gp"),
        db=db,
        clinic=clinic,
    )

    assert response["role"] == "gp"
    assert "access_token" not in response and "refresh_token" not in response
    assert captured.get("workspace_read_only", False) is False
    assert captured.get("allow_refresh", True) is True


@pytest.mark.asyncio
async def test_resend_otp_register_returns_404_for_missing_registration():
    request = SimpleNamespace()
    db = _FakeDB(query_results={PendingRegistration: None})
    payload = ResendOTPRequest(flow="register", registration_id="reg-missing-1")

    with pytest.raises(HTTPException) as exc:
        await auth.resend_otp.__wrapped__(request=request, payload=payload, db=db)

    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_resend_otp_register_returns_503_on_sms_failure(monkeypatch):
    request = SimpleNamespace()
    pending = PendingRegistration(
        id="reg-12345678",
        phone="+998901234567",
        role="patient",
        full_name="Demo User",
        password_hash="hashed",
        otp_hash="old-hash",
        otp_expires_at=datetime.now(timezone.utc),
        attempts=0,
        is_verified=False,
    )
    db = _FakeDB(query_results={PendingRegistration: pending})
    payload = ResendOTPRequest(flow="register", registration_id="reg-12345678")

    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "222333")

    async def _mock_send_sms(phone, otp):
        return {"success": False, "provider": "mock"}

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _mock_send_sms)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _mock_send_sms)

    with pytest.raises(HTTPException) as exc:
        await auth.resend_otp.__wrapped__(request=request, payload=payload, db=db)

    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_resend_otp_password_reset_inactive_user_returns_generic():
    request = SimpleNamespace()
    payload = ResendOTPRequest(flow="password_reset", phone="+998901234567")
    db = _FakeDB(
        query_results={User: User(id=9, phone="+998901234567", role="patient", is_active=False)}
    )

    response = await auth.resend_otp.__wrapped__(request=request, payload=payload, db=db)
    assert response["status"] == "sent"
    assert response["message"] == auth.FORGOT_PASSWORD_GENERIC_MESSAGE
    assert "otp_code" not in response


@pytest.mark.asyncio
async def test_resend_otp_password_reset_returns_503_when_sms_fails(monkeypatch):
    request = SimpleNamespace()
    payload = ResendOTPRequest(flow="password_reset", phone="+998901234567")
    db = _FakeDB(
        query_results={User: User(id=5, phone="+998901234567", role="patient", is_active=True)}
    )

    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "555000")
    monkeypatch.setattr(auth.otp_service, "store_otp", lambda phone, otp: None)

    async def _mock_send_sms(phone, otp):
        return {"success": False, "provider": "mock"}

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _mock_send_sms)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _mock_send_sms)

    with pytest.raises(HTTPException) as exc:
        await auth.resend_otp.__wrapped__(request=request, payload=payload, db=db)

    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_register_returns_400_when_phone_already_registered():
    request = SimpleNamespace()
    existing_user = User(id=1, phone="+998901234567", role="patient", is_active=True)
    db = _FakeDB(query_results={User: existing_user})
    payload = RegisterRequest(
        phone="+998901234567",
        password="NewUser123",
        confirm_password="NewUser123",
        full_name="Test User",
        role="patient",
    )

    with pytest.raises(HTTPException) as exc:
        await auth.register.__wrapped__(request=request, payload=payload, db=db)

    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_register_reuses_existing_pending_registration_id(monkeypatch):
    request = SimpleNamespace()
    pending = PendingRegistration(
        id="reg-existing-42",
        phone="+998901234567",
        role="patient",
        full_name="Old Name",
        password_hash="old-hash",
        otp_hash="old-otp-hash",
        otp_expires_at=datetime.now(timezone.utc),
        attempts=3,
        is_verified=False,
    )
    db = _FakeDB(query_results={User: None, PendingRegistration: pending})
    payload = RegisterRequest(
        phone="+998901234567",
        password="BrandNew123",
        confirm_password="BrandNew123",
        full_name="New Name",
        role="doctor",
    )

    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "101010")

    async def _mock_send_sms(phone, otp):
        return {"success": True, "provider": "mock"}

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _mock_send_sms)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _mock_send_sms)

    response = await auth.register.__wrapped__(request=request, payload=payload, db=db)
    assert response["registration_id"] == "reg-existing-42"
    assert pending.full_name == "New Name"
    assert pending.role == "doctor"
    assert pending.attempts == 0


def test_register_verify_returns_404_when_registration_not_found():
    request = _fake_request()
    payload = RegisterVerifyRequest(registration_id="reg-missing-1", otp="123456")
    db = _FakeDB(query_results={PendingRegistration: None})

    with pytest.raises(HTTPException) as exc:
        auth.register_verify.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 404


def test_register_verify_returns_400_when_otp_expired():
    request = _fake_request()
    pending = PendingRegistration(
        id="reg-11112222",
        phone="+998901234567",
        role="patient",
        full_name="Demo User",
        password_hash="hash",
        otp_hash="hash-otp",
        otp_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        attempts=0,
        is_verified=False,
    )
    payload = RegisterVerifyRequest(registration_id="reg-11112222", otp="123456")
    db = _FakeDB(query_results={PendingRegistration: pending})

    with pytest.raises(HTTPException) as exc:
        auth.register_verify.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 400


def test_register_verify_returns_429_when_attempt_limit_reached():
    request = _fake_request()
    pending = PendingRegistration(
        id="reg-33334444",
        phone="+998901234567",
        role="patient",
        full_name="Demo User",
        password_hash="hash",
        otp_hash="hash-otp",
        otp_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        attempts=auth.REGISTRATION_OTP_MAX_ATTEMPTS,
        is_verified=False,
    )
    payload = RegisterVerifyRequest(registration_id="reg-33334444", otp="123456")
    db = _FakeDB(query_results={PendingRegistration: pending})

    with pytest.raises(HTTPException) as exc:
        auth.register_verify.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 429


def test_register_verify_invalid_otp_increments_attempts():
    request = _fake_request()
    pending = PendingRegistration(
        id="reg-55556666",
        phone="+998901234567",
        role="patient",
        full_name="Demo User",
        password_hash="hash",
        otp_hash=auth._hash_registration_otp("reg-55556666", "999999"),
        otp_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        attempts=0,
        is_verified=False,
    )
    payload = RegisterVerifyRequest(registration_id="reg-55556666", otp="111111")
    db = _FakeDB(query_results={PendingRegistration: pending})

    with pytest.raises(HTTPException) as exc:
        auth.register_verify.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 400
    assert pending.attempts == 1
    assert db.did_commit is True


def test_register_verify_success_marks_pending_and_returns_tokens(monkeypatch):
    request = _fake_request()
    pending = PendingRegistration(
        id="reg-77778888",
        phone="+998901234567",
        role="patient",
        full_name="Demo User",
        password_hash="hash",
        otp_hash=auth._hash_registration_otp("reg-77778888", "222333"),
        otp_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        attempts=0,
        is_verified=False,
    )
    payload = RegisterVerifyRequest(registration_id="reg-77778888", otp="222333")
    db = _FakeDB(query_results={PendingRegistration: pending, User: None})

    monkeypatch.setattr(auth, "_ensure_initial_clinic_access", lambda db, user, clinic: None)
    monkeypatch.setattr(auth, "_resolve_login_clinic", lambda db, user, clinic: clinic)
    monkeypatch.setattr(auth, "_build_auth_context", lambda db, user, clinic: {"has_access": True})
    monkeypatch.setattr(
        auth,
        "_build_token_response",
        lambda request, db, user, clinic, access_context, device_label, response=None: {
            "access_token": "a",
            "refresh_token": "r",
            "token_type": "bearer",
            "expires_in": 1800,
            "user_id": user.id or 1,
            "role": user.role,
            "current_clinic_id": clinic.id,
            "phone_verified": True,
        },
    )

    response = auth.register_verify.__wrapped__(
        request=request, response=_fake_response(), payload=payload, db=db, clinic=_fake_clinic()
    )
    assert response["access_token"] == "a"
    assert pending.is_verified is True
    assert pending.verified_at is not None
    assert any(isinstance(obj, User) for obj in db.added)


def test_ensure_initial_clinic_access_creates_doctor_profile_if_missing():
    doctor_user = User(id=99, role="doctor", is_active=True, phone_verified=True)
    clinic = _fake_clinic()
    db = _FakeDB(query_results={Doctor: None, DoctorClinicMembership: None})

    auth._ensure_initial_clinic_access(db, doctor_user, clinic)

    assert any(isinstance(obj, Doctor) and obj.user_id == 99 for obj in db.added)


@pytest.mark.asyncio
async def test_forgot_password_returns_503_when_sms_fails(monkeypatch):
    request = SimpleNamespace()
    payload = ForgotPasswordRequest(phone="+998901234567")
    db = _FakeDB(
        query_results={User: User(id=12, phone="+998901234567", role="patient", is_active=True)}
    )

    monkeypatch.setattr(auth.otp_service, "generate_otp", lambda: "000111")
    monkeypatch.setattr(auth.otp_service, "store_otp", lambda phone, otp: None)

    async def _mock_send_sms(phone, otp):
        return {"success": False, "provider": "mock"}

    monkeypatch.setattr(auth.sms_service, "send_register_otp", _mock_send_sms)
    monkeypatch.setattr(auth.sms_service, "send_reset_password_otp", _mock_send_sms)

    with pytest.raises(HTTPException) as exc:
        await auth.forgot_password.__wrapped__(request=request, payload=payload, db=db)

    assert exc.value.status_code == 503


def test_verify_password_reset_otp_rejects_invalid_otp(monkeypatch):
    request = SimpleNamespace()
    payload = SimpleNamespace(phone="+998901234567", otp="000000")
    db = _FakeDB(
        query_results={User: User(id=1, phone="+998901234567", role="patient", is_active=True)}
    )
    monkeypatch.setattr(auth.otp_service, "verify_otp", lambda phone, otp: (False, "Invalid OTP"))

    verify_endpoint = getattr(auth, "verify_password_reset_otp", None)
    assert callable(verify_endpoint), "password-reset OTP verification endpoint is missing"
    with pytest.raises(HTTPException) as exc:
        verify_endpoint.__wrapped__(request=request, payload=payload, db=db)

    assert exc.value.status_code == 400
    assert exc.value.detail == auth.RESET_PASSWORD_INVALID_OTP_MESSAGE


def test_reset_password_rejects_expired_proof(monkeypatch):
    request = SimpleNamespace()
    payload = SimpleNamespace(
        reset_token="expired-reset-proof",
        new_password="NewPass123",
        confirm_new_password="NewPass123",
    )
    token_model = getattr(auth, "PasswordResetToken", None)
    assert token_model is not None, "password-reset proof model is missing"
    proof = SimpleNamespace(
        user_id=1,
        used_at=None,
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    db = _FakeDB(query_results={token_model: proof})

    with pytest.raises(HTTPException) as exc:
        auth.reset_password.__wrapped__(request=request, payload=payload, db=db)

    assert exc.value.status_code == 400
    assert exc.value.detail == auth.RESET_PASSWORD_INVALID_TOKEN_MESSAGE


def test_refresh_rejects_missing_refresh_token():
    request = _fake_request()
    payload = RefreshTokenRequest(refresh_token="")
    db = _FakeDB()

    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 400


def test_refresh_rejects_when_sid_missing(monkeypatch):
    request = _fake_request()
    payload = RefreshTokenRequest(refresh_token="old-refresh")
    db = _FakeDB()
    monkeypatch.setattr(auth, "decode_refresh_token", lambda token: {"sub": "1"})

    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 401


def test_refresh_rejects_malformed_sid(monkeypatch):
    request = _fake_request()
    payload = RefreshTokenRequest(refresh_token="old-refresh")
    db = _FakeDB()
    monkeypatch.setattr(auth, "decode_refresh_token", lambda token: {"sub": "1", "sid": "not-int"})

    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 401


def test_refresh_rejects_missing_session(monkeypatch):
    request = _fake_request()
    payload = RefreshTokenRequest(refresh_token="old-refresh")
    db = _FakeDB(query_results={UserSession: None})
    monkeypatch.setattr(auth, "decode_refresh_token", lambda token: {"sub": "1", "sid": "10"})

    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 401


def test_refresh_rejects_expired_session_and_revokes(monkeypatch):
    request = _fake_request()
    payload = RefreshTokenRequest(refresh_token="old-refresh")
    session = UserSession(
        id=10,
        user_id=1,
        token_hash="anything",
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    db = _FakeDB(query_results={UserSession: session})
    monkeypatch.setattr(auth, "decode_refresh_token", lambda token: {"sub": "1", "sid": "10"})

    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 401
    assert session.is_active is False
    assert session.revoked_at is not None
    assert db.did_commit is True


def test_refresh_rejects_hash_mismatch_and_revokes(monkeypatch):
    request = _fake_request()
    payload = RefreshTokenRequest(refresh_token="old-refresh")
    session = UserSession(
        id=11,
        user_id=1,
        token_hash="expected-hash",
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
    )
    db = _FakeDB(query_results={UserSession: session})
    monkeypatch.setattr(auth, "decode_refresh_token", lambda token: {"sub": "1", "sid": "11"})
    monkeypatch.setattr(auth, "sha256_hex", lambda token: "other-hash")

    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 401
    assert session.is_active is False
    assert session.revoked_at is not None
    assert db.did_commit is True


def test_refresh_rejects_inactive_user(monkeypatch):
    request = _fake_request()
    payload = RefreshTokenRequest(refresh_token="old-refresh")
    session = UserSession(
        id=12,
        user_id=5,
        token_hash="h::old-refresh",
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
    )
    user = User(id=5, phone="+998901234567", role="patient", is_active=False)
    db = _FakeDB(query_results={UserSession: session, User: user})
    monkeypatch.setattr(auth, "decode_refresh_token", lambda token: {"sub": "5", "sid": "12"})
    monkeypatch.setattr(auth, "sha256_hex", lambda token: f"h::{token}")

    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 403


def test_refresh_success_rotates_tokens(monkeypatch):
    request = _fake_request()
    payload = RefreshTokenRequest(refresh_token="old-refresh")
    session = UserSession(
        id=13,
        user_id=6,
        token_hash="h::old-refresh",
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
    )
    user = User(id=6, phone="+998901234567", role="patient", is_active=True, phone_verified=True)
    db = _FakeDB(query_results={UserSession: session, User: user})

    refresh_exp = datetime.now(timezone.utc) + timedelta(days=30)
    monkeypatch.setattr(auth, "decode_refresh_token", lambda token: {"sub": "6", "sid": "13"})
    monkeypatch.setattr(auth, "sha256_hex", lambda token: f"h::{token}")
    monkeypatch.setattr(auth, "_build_auth_context", lambda db, user, clinic: {"has_access": False})
    monkeypatch.setattr(auth, "create_access_token", lambda **kwargs: "new-access")
    monkeypatch.setattr(
        auth, "create_refresh_token", lambda **kwargs: ("new-refresh", "new-jti", refresh_exp)
    )
    monkeypatch.setattr(auth.settings, "ACCESS_TOKEN_EXPIRE_MINUTES", 1440)

    response = auth.refresh.__wrapped__(
        request=request, response=_fake_response(), payload=payload, db=db, clinic=_fake_clinic()
    )
    assert response["access_token"] == "new-access"
    assert response["refresh_token"] == "new-refresh"
    assert response["current_clinic_id"] is None
    assert response["expires_in"] == 86_400
    assert session.token_hash == "h::new-refresh"
    assert session.expires_at == refresh_exp
    assert db.did_commit is True


def test_refresh_reports_a_pending_temporary_password_change(monkeypatch):
    """/refresh returns a TokenResponse; the app routes to the change-password
    screen on this flag exactly as it does after /login. Without it, refreshing
    a temp-password session mid-flow reports must_change_password=False and the
    gate at get_current_user() only surfaces on the NEXT request.
    """
    request = _fake_request()
    payload = RefreshTokenRequest(refresh_token="old-refresh")
    session = UserSession(
        id=14,
        user_id=8,
        token_hash="h::old-refresh",
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
    )
    user = User(
        id=8, phone="+998901234568", role="doctor", is_active=True, phone_verified=True,
        must_change_password=True,
    )
    db = _FakeDB(query_results={UserSession: session, User: user})

    refresh_exp = datetime.now(timezone.utc) + timedelta(days=30)
    monkeypatch.setattr(auth, "decode_refresh_token", lambda token: {"sub": "8", "sid": "14"})
    monkeypatch.setattr(auth, "sha256_hex", lambda token: f"h::{token}")
    monkeypatch.setattr(auth, "_build_auth_context", lambda db, user, clinic: {"has_access": False})
    monkeypatch.setattr(auth, "create_access_token", lambda **kwargs: "new-access")
    monkeypatch.setattr(
        auth, "create_refresh_token", lambda **kwargs: ("new-refresh", "new-jti", refresh_exp)
    )

    response = auth.refresh.__wrapped__(
        request=request, response=_fake_response(), payload=payload, db=db, clinic=_fake_clinic()
    )
    assert response["must_change_password"] is True


def test_me_returns_expected_shape_without_extra_fields():
    user = User(
        id=21,
        phone="+998901234567",
        role="patient",
        is_active=True,
        full_name="Demo User",
        phone_verified=True,
    )
    user.current_has_clinic_access = True

    class _FakeQuery:
        def filter(self, *_, **__):
            return self

        def first(self):
            return None

    class _FakeDB:
        def query(self, *_args, **_kwargs):
            return _FakeQuery()

    response = auth.me(
        current_user=user,
        clinic=_fake_clinic(),
        db=_FakeDB(),
    )
    assert response["id"] == 21
    assert response["current_clinic_id"] == 1
    assert "user_id" not in response
    assert "onboarding_completed" in response
    assert response["onboarding_completed"] is False


# Telegram link tests removed: TelegramLinkRequest and telegram_link were
# removed from auth.py. These tests are obsolete.


def test_list_sessions_returns_normalized_flags():
    """is_active normalization: True only when DB flag=True AND revoked_at IS NULL.

    Uses real SQLite so the endpoint's lazy-cleanup query and result-set
    filtering behave faithfully (not masked by a fake DB that ignores filters).
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.db.database import Base
    from tests.conftest_sqlite_helper import create_all_sqlite_safe

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    # Register UserSession model so it ends up in metadata before create_all.
    import app.models.user_session  # noqa: F401
    import app.models.user  # noqa: F401

    create_all_sqlite_safe(engine, Base)
    Session = sessionmaker(bind=engine)
    db = Session()

    now = datetime.now(timezone.utc)
    for sid, active, revoked in [
        (1, True, None),  # genuinely active
        (2, True, now),  # flagged active but already revoked
        (3, False, None),  # explicitly inactive, not revoked
    ]:
        db.add(
            UserSession(
                id=sid,
                user_id=40,
                is_active=active,
                revoked_at=revoked,
                created_at=now,
                expires_at=now + timedelta(days=1),
                last_seen_at=now,  # recent — avoids stale-cleanup trigger
            )
        )
    db.commit()

    current_user = User(id=40, phone="+998901234567", role="patient", is_active=True)
    response = auth.list_sessions(include_revoked=True, current_user=current_user, db=db)

    db.close()

    flags = {s["id"]: s["is_active"] for s in response["sessions"]}
    assert len(response["sessions"]) == 3
    assert flags[1] is True
    assert flags[2] is False
    assert flags[3] is False


# ─── Security-event logging (audit: auth events must be logged, PHI-free) ─────


def test_login_failure_is_logged_without_phi(caplog):
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})
    payload = LoginRequest(phone="+998901234567", password="secret123")
    db = _FakeDB(query_results={User: None})

    with caplog.at_level("WARNING"):
        with pytest.raises(HTTPException):
            auth.login.__wrapped__(
                request=request,
                response=_fake_response(),
                payload=payload,
                db=db,
                clinic=_fake_clinic(),
            )

    text = caplog.text
    assert "auth_login_failed" in text
    # PHI must never appear in logs.
    assert "+998901234567" not in text
    assert "secret123" not in text


def test_login_success_is_logged(caplog, monkeypatch):
    request = _fake_request()
    payload = LoginRequest(phone="+998901234567", password="secret123")
    user = User(id=7, phone="+998901234567", role="patient", is_active=True, hashed_password="hash")
    db = _FakeDB(query_results={User: user})

    monkeypatch.setattr(auth, "verify_password", lambda raw, hashed: True)
    monkeypatch.setattr(auth, "_resolve_login_clinic", lambda db, user, requested: requested)
    monkeypatch.setattr(auth, "_build_auth_context", lambda db, user, clinic: {"has_access": True})
    monkeypatch.setattr(
        auth,
        "_build_token_response",
        lambda request, db, user, clinic, access_context, device_label, response=None: {
            "access_token": "a"
        },
    )

    with caplog.at_level("INFO"):
        auth.login.__wrapped__(
            request=request,
            response=_fake_response(),
            payload=payload,
            db=db,
            clinic=_fake_clinic(),
        )

    assert "auth_login_success" in caplog.text
    assert "user_id=7" in caplog.text
    assert "+998901234567" not in caplog.text


def test_login_rejects_an_expired_temporary_password(monkeypatch):
    user = User(
        id=7, phone="+998901234567", role="doctor", is_active=True, hashed_password="hash",
        must_change_password=True,
        temp_password_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    monkeypatch.setattr(auth, "verify_password", lambda raw, hashed: True)

    with pytest.raises(AppException) as exc:
        auth.login.__wrapped__(
            request=_fake_request(), response=_fake_response(),
            payload=LoginRequest(phone="+998901234567", password="secret123"),
            db=_FakeDB(query_results={User: user}), clinic=_fake_clinic(),
        )

    assert exc.value.status_code == 401
    assert exc.value.code == "TEMP_PASSWORD_EXPIRED"


def test_workspace_access_route_schema_publishes_no_bearer_token():
    route = next(r for r in auth.router.routes if getattr(r, "path", "").endswith("/workspace-access"))
    fields = set(route.response_model.model_fields)
    assert "access_token" not in fields and "refresh_token" not in fields
    assert {"role", "current_clinic_slug", "csrf_token", "workspace_read_only"} <= fields

@pytest.mark.parametrize("enabled,host,status", [(False, "api-staging.uzcure.com", 404), (True, "api.uzcure.com", 404), (True, "api-staging.uzcure.com", 200)])
def test_system_admin_workspace_is_staging_only(monkeypatch, enabled, host, status):
    user = User(id=77, phone="+998900000077", role="admin", is_active=True, hashed_password="unused")
    db = _FakeDB(query_results={User: user})
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_ENABLED", True)
    monkeypatch.setattr(auth.settings, "WORKSPACE_SYSTEM_ADMIN_ACCESS_ENABLED", enabled)
    monkeypatch.setattr(auth.settings, "WORKSPACE_ACCESS_SYSTEM_ADMIN_PHONE", "+998900000077")
    monkeypatch.setattr(auth, "_resolve_login_clinic", lambda db, user, requested: requested)
    monkeypatch.setattr(auth, "_build_auth_context", lambda *args: {"has_access": True})
    issued = []
    monkeypatch.setattr(auth, "_build_token_response", lambda *args, **kwargs: issued.append(True) or {"role": "admin"})
    if status == 404:
        with pytest.raises(HTTPException) as error:
            auth.workspace_access.__wrapped__(request=_fake_request(host), response=_fake_response(), payload=WorkspaceAccessRequest(role="system_admin"), db=db, clinic=_fake_clinic())
        assert error.value.status_code == 404
        assert not issued
    else:
        result = auth.workspace_access.__wrapped__(request=_fake_request(host), response=_fake_response(), payload=WorkspaceAccessRequest(role="system_admin"), db=db, clinic=_fake_clinic())
        assert result["role"] == "admin"
        assert issued == [True]
