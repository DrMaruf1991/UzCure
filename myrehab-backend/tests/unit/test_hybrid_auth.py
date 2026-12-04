"""
Tests for hybrid authentication (Cookie OR Authorization header).

Phase 3: JWT Cookie + Hybrid Auth — HIPAA-compliant web+mobile support.
Covers app/api/deps/__init__.py :: get_token_from_request
and role-checker factory functions.
"""
import pytest
from types import SimpleNamespace
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import (
    get_token_from_request,
    require_patient,
    require_doctor,
    require_admin,
    require_roles,
    require_nurse,
    require_caregiver,
    require_clinic_admin,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_request(cookies: dict | None = None):
    return SimpleNamespace(
        headers={},
        client=SimpleNamespace(host="127.0.0.1"),
        cookies=cookies or {},
    )


def _credentials(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _fake_user(role: str, is_active: bool = True):
    return SimpleNamespace(id=1, role=role, is_active=is_active)


# ---------------------------------------------------------------------------
# get_token_from_request
# ---------------------------------------------------------------------------

def test_cookie_takes_priority_over_header():
    """Cookie mavjud bo'lsa, header e'tiborga olinmaydi."""
    token = get_token_from_request(
        request=_make_request(cookies={"mr_at": "cookie-token"}),
        credentials=_credentials("header-token"),
    )
    assert token == "cookie-token"


def test_legacy_cookie_name_still_works():
    """Legacy ``access_token`` cookie is accepted during rollout."""
    token = get_token_from_request(
        request=_make_request(cookies={"access_token": "legacy-token"}),
        credentials=None,
    )
    assert token == "legacy-token"


def test_header_used_when_no_cookie():
    """Cookie yo'q, header ishlatiladi."""
    token = get_token_from_request(
        request=_make_request(),
        credentials=_credentials("header-token"),
    )
    assert token == "header-token"


def test_raises_401_when_neither_cookie_nor_header():
    """Cookie ham, header ham yo'q — 401 qaytariladi."""
    with pytest.raises(HTTPException) as exc:
        get_token_from_request(request=_make_request(), credentials=None)
    assert exc.value.status_code == 401


def test_raises_401_has_www_authenticate_header():
    """401 da WWW-Authenticate: Bearer header bo'lishi kerak."""
    with pytest.raises(HTTPException) as exc:
        get_token_from_request(request=_make_request(), credentials=None)
    assert exc.value.headers.get("WWW-Authenticate") == "Bearer"


def test_empty_cookie_string_falls_back_to_header():
    """Bo'sh cookie string falsy — header ishlatiladi."""
    token = get_token_from_request(
        request=_make_request(cookies={"mr_at": ""}),
        credentials=_credentials("mobile-token"),
    )
    assert token == "mobile-token"


def test_empty_cookie_no_header_raises_401():
    """Bo'sh cookie, header yo'q — 401."""
    with pytest.raises(HTTPException) as exc:
        get_token_from_request(
            request=_make_request(cookies={"mr_at": ""}),
            credentials=None,
        )
    assert exc.value.status_code == 401


# ---------------------------------------------------------------------------
# Role checker factories
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_require_patient_allows_patient():
    checker = require_patient()
    user = _fake_user("patient")
    result = await checker(current_user=user)
    assert result is user


@pytest.mark.asyncio
async def test_require_patient_blocks_doctor():
    checker = require_patient()
    with pytest.raises(HTTPException) as exc:
        await checker(current_user=_fake_user("doctor"))
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_require_doctor_allows_doctor():
    checker = require_doctor()
    user = _fake_user("doctor")
    result = await checker(current_user=user)
    assert result is user


@pytest.mark.asyncio
async def test_require_doctor_refuses_admin():
    """Pinned "allows admin" until 2026-09-29. The doctor surface is clinical;
    system administration is not clinical access (app/api/deps/patient_access.py)."""
    checker = require_doctor()
    with pytest.raises(HTTPException) as exc:
        await checker(current_user=_fake_user("admin"))
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_require_doctor_blocks_patient():
    checker = require_doctor()
    with pytest.raises(HTTPException) as exc:
        await checker(current_user=_fake_user("patient"))
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_require_admin_allows_admin():
    checker = require_admin()
    user = _fake_user("admin")
    result = await checker(current_user=user)
    assert result is user


@pytest.mark.asyncio
async def test_require_admin_blocks_doctor():
    checker = require_admin()
    with pytest.raises(HTTPException) as exc:
        await checker(current_user=_fake_user("doctor"))
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_require_roles_allows_matching():
    checker = require_roles(["doctor", "nurse"])
    user = _fake_user("nurse")
    result = await checker(current_user=user)
    assert result is user


@pytest.mark.asyncio
async def test_require_roles_blocks_non_matching():
    checker = require_roles(["doctor", "nurse"])
    with pytest.raises(HTTPException) as exc:
        await checker(current_user=_fake_user("patient"))
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_require_nurse_allows_nurse():
    checker = require_nurse()
    user = _fake_user("nurse")
    result = await checker(current_user=user)
    assert result is user


@pytest.mark.asyncio
async def test_require_nurse_allows_doctor():
    checker = require_nurse()
    result = await checker(current_user=_fake_user("doctor"))
    assert result.role == "doctor"


@pytest.mark.asyncio
async def test_require_nurse_blocks_patient():
    checker = require_nurse()
    with pytest.raises(HTTPException) as exc:
        await checker(current_user=_fake_user("patient"))
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_require_caregiver_allows_caregiver():
    checker = require_caregiver()
    user = _fake_user("caregiver")
    result = await checker(current_user=user)
    assert result is user


@pytest.mark.asyncio
async def test_require_caregiver_blocks_patient():
    checker = require_caregiver()
    with pytest.raises(HTTPException) as exc:
        await checker(current_user=_fake_user("patient"))
    assert exc.value.status_code == 403


_FAKE_CLINIC = SimpleNamespace(id=1, slug="default", is_active=True)


@pytest.mark.asyncio
async def test_require_clinic_admin_allows_clinic_admin_with_membership(monkeypatch):
    # clinic_admin who administers the resolved clinic passes the gate.
    monkeypatch.setattr(
        "app.api.deps.build_user_clinic_access_context",
        lambda *a, **k: {"has_access": True},
    )
    checker = require_clinic_admin()
    user = _fake_user("clinic_admin")
    result = await checker(current_user=user, db=None, clinic=_FAKE_CLINIC)
    assert result is user


@pytest.mark.asyncio
async def test_require_clinic_admin_blocks_clinic_admin_without_membership(monkeypatch):
    # clinic_admin targeting a clinic they do NOT administer → 403.
    def _raise(*a, **k):
        raise HTTPException(status_code=403, detail="no membership")
    monkeypatch.setattr(
        "app.api.deps.build_user_clinic_access_context", _raise
    )
    checker = require_clinic_admin()
    with pytest.raises(HTTPException) as exc:
        await checker(current_user=_fake_user("clinic_admin"), db=None, clinic=_FAKE_CLINIC)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_require_clinic_admin_allows_admin():
    # Super-admin spans clinics; gate is a no-op (has_access always True).
    checker = require_clinic_admin()
    result = await checker(current_user=_fake_user("admin"), db=None, clinic=_FAKE_CLINIC)
    assert result.role == "admin"


@pytest.mark.asyncio
async def test_require_clinic_admin_blocks_doctor():
    checker = require_clinic_admin()
    with pytest.raises(HTTPException) as exc:
        await checker(current_user=_fake_user("doctor"), db=None, clinic=_FAKE_CLINIC)
    assert exc.value.status_code == 403
