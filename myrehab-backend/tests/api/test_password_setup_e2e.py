"""E2E tests for POST /api/auth/setup-password.

Uses FastAPI TestClient + SQLite in-memory DB (same pattern as the rest of
the test suite).  Each test exercises the full HTTP stack: request → endpoint
→ DB → response.

Scenarios:
  1. Happy path — valid token → password set, token marked used
  2. Token not found → 400
  3. Token already used → 400
  4. Token expired → 400
  5. Password too short (< 8 chars) → 422
  6. Token can only be used once (idempotency)
"""
import os
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-32-chars-padded!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///test_myrehab.db")
os.environ.setdefault("ENCRYPTION_KEY_V1", "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-placeholder-key-for-tests-only")

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


from app.db.database import get_db
from app.main import app
from app.models.password_setup_token import PasswordSetupToken
from app.models.user import User
from app.models.user_session import UserSession


# ─── In-memory test database setup ───────────────────────────────────────────
# We only create the tables exercised by these tests to avoid the SQLite
# ARRAY-type incompatibility present in other models (e.g. eb_evidence_store).

TEST_DB_URL = "sqlite:///./test_setup_e2e.db"

engine = create_engine(TEST_DB_URL, connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(scope="module", autouse=True)
def setup_tables():
    create_tables(engine, User)
    create_tables(engine, PasswordSetupToken)
    # Setting the password ends every session the account had.
    create_tables(engine, UserSession)
    yield
    drop_tables(engine, UserSession)
    drop_tables(engine, PasswordSetupToken)
    drop_tables(engine, User)


@pytest.fixture()
def db_session():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


@pytest.fixture()
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _make_patient_user(db, phone: str = "+998901234567") -> User:
    user = User(
        role="patient",
        hashed_password="!PENDING_REGISTRATION",
        is_active=True,
        phone_verified=False,
    )
    user.phone = phone
    user.full_name = "Test Patient"
    db.add(user)
    db.flush()
    return user


def _make_valid_token(db, user_id: int) -> PasswordSetupToken:
    tok = PasswordSetupToken.create_for_user(user_id)
    db.add(tok)
    db.flush()
    return tok


def _make_expired_token(db, user_id: int) -> PasswordSetupToken:
    tok = PasswordSetupToken(
        token="expired_token_abc123def456ghi7",
        user_id=user_id,
        expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    db.add(tok)
    db.flush()
    return tok


def _make_used_token(db, user_id: int) -> PasswordSetupToken:
    tok = PasswordSetupToken.create_for_user(user_id)
    tok.is_used = True
    tok.used_at = datetime.now(timezone.utc)
    db.add(tok)
    db.flush()
    return tok


# ─── Tests ───────────────────────────────────────────────────────────────────

def test_setup_password_happy_path(client, db_session):
    """Valid token → 200, password set, token marked as used."""
    user = _make_patient_user(db_session)
    tok = _make_valid_token(db_session, user.id)
    db_session.commit()

    resp = client.post("/api/auth/setup-password", json={
        "token": tok.token,
        "new_password": "SecurePass123!",
    })

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "success"

    # Reload from DB to verify side-effects
    db_session.expire_all()
    updated_user = db_session.query(User).filter(User.id == user.id).first()
    updated_tok = db_session.query(PasswordSetupToken).filter(PasswordSetupToken.id == tok.id).first()

    assert updated_user.hashed_password != "!PENDING_REGISTRATION"
    assert updated_user.phone_verified is True
    assert updated_tok.is_used is True
    assert updated_tok.used_at is not None


def test_setup_password_token_not_found(client, db_session):
    """Non-existent token → 400."""
    resp = client.post("/api/auth/setup-password", json={
        "token": "nonexistent_token_xyz_padding_here",
        "new_password": "SecurePass123!",
    })
    assert resp.status_code == 400


def test_setup_password_expired_token(client, db_session):
    """Expired token → 400."""
    user = _make_patient_user(db_session, phone="+998901111111")
    tok = _make_expired_token(db_session, user.id)
    db_session.commit()

    resp = client.post("/api/auth/setup-password", json={
        "token": tok.token,
        "new_password": "SecurePass123!",
    })
    assert resp.status_code == 400
    body = resp.json()
    error_msg = str(body.get("detail") or body.get("message") or body.get("error") or "")
    assert "expired" in error_msg.lower()


def test_setup_password_already_used_token(client, db_session):
    """Already used token → 400."""
    user = _make_patient_user(db_session, phone="+998902222222")
    tok = _make_used_token(db_session, user.id)
    db_session.commit()

    resp = client.post("/api/auth/setup-password", json={
        "token": tok.token,
        "new_password": "SecurePass123!",
    })
    assert resp.status_code == 400


def test_setup_password_too_short(client, db_session):
    """Password shorter than 8 characters → 422 validation error."""
    user = _make_patient_user(db_session, phone="+998903333333")
    tok = _make_valid_token(db_session, user.id)
    db_session.commit()

    resp = client.post("/api/auth/setup-password", json={
        "token": tok.token,
        "new_password": "abc",
    })
    assert resp.status_code == 422


def test_setup_password_idempotency(client, db_session):
    """Same token cannot be used twice."""
    user = _make_patient_user(db_session, phone="+998904444444")
    tok = _make_valid_token(db_session, user.id)
    db_session.commit()

    first = client.post("/api/auth/setup-password", json={
        "token": tok.token,
        "new_password": "FirstPassword1!",
    })
    assert first.status_code == 200

    second = client.post("/api/auth/setup-password", json={
        "token": tok.token,
        "new_password": "AnotherPassword2!",
    })
    assert second.status_code == 400

    # Password remains what was set on first use
    db_session.expire_all()
    updated_user = db_session.query(User).filter(User.id == user.id).first()
    from app.core.security import verify_password
    assert verify_password("FirstPassword1!", updated_user.hashed_password)
    assert not verify_password("AnotherPassword2!", updated_user.hashed_password)


def test_setup_password_missing_fields(client, db_session):
    """Missing token field → 422."""
    resp = client.post("/api/auth/setup-password", json={"new_password": "SecurePass123!"})
    assert resp.status_code == 422


def test_setup_password_sms_length_constraint():
    """Universal ACCOUNT_SETUP_LINK_TEMPLATE never exceeds 159 chars for any role."""
    from app.services.sms_service import SMSService
    import secrets

    sample_token = secrets.token_urlsafe(24)  # 32 chars
    url = f"https://app.uzcure.com/sp/{sample_token}"
    message = SMSService.ACCOUNT_SETUP_LINK_TEMPLATE.format(url=url)

    assert len(message) <= 159, (
        f"SMS exceeds 159 chars ({len(message)}): {message}"
    )
