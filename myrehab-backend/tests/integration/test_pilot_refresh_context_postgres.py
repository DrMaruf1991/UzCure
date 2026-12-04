"""Refresh the actual issuer's tokens through real PostgreSQL, across clinic hosts."""

from types import SimpleNamespace

import jwt
import pytest
from fastapi import HTTPException, Response

from app.api.endpoints import auth
from app.core.config import settings
from app.core.security import decode_refresh_token, decode_token, sha256_hex
from app.models.clinic import Clinic
from app.models.patient import Patient
from app.models.user import User
from app.models.user_session import UserSession
from app.schemas.auth import RefreshTokenRequest
from tests.integration import test_pilot_enrollment_authority_postgres as enrollment_contract

enrollment_db = enrollment_contract.enrollment_db
pytestmark = enrollment_contract.pytestmark


def request():
    return SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        cookies={},
        headers={"user-agent": "pilot-regression"},
    )


def issue(db, *, workspace=True, read_only=False):
    db.add(Patient(user_id=4, clinic_id=1, enrollment_status="active"))
    db.commit()
    return auth._build_token_response(
        request=request(),
        db=db,
        user=db.get(User, 4),
        clinic=db.get(Clinic, 1),
        access_context={"has_access": True},
        device_label="workspace:patient" if workspace else "password",
        workspace_session=workspace,
        workspace_read_only=read_only,
        response=Response(),
    )


def sign_context(db, issued, *, workspace=True, read_only=False, legacy=False):
    """Freeze a valid signed input independently of the separately tested issuer."""
    claims = decode_refresh_token(issued["refresh_token"])
    for name in (
        "current_clinic_id",
        "workspace_session",
        "workspace_read_only",
        "session_context_version",
    ):
        claims.pop(name, None)
    if not legacy:
        claims.update(
            current_clinic_id=1,
            workspace_session=workspace,
            workspace_read_only=read_only,
            session_context_version=1,
        )
    token = jwt.encode(claims, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    db.get(UserSession, int(claims["sid"])).token_hash = sha256_hex(token)
    db.commit()
    return token


@pytest.mark.parametrize("read_only", [False, True])
def test_refresh_issuer_preserves_workspace_identity_and_clinic(enrollment_db, read_only):
    issued = issue(enrollment_db, read_only=read_only)
    claims = decode_refresh_token(issued["refresh_token"])
    assert claims.get("current_clinic_id") == 1
    assert claims.get("workspace_session") is True
    assert bool(claims.get("workspace_read_only")) is read_only


@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("host_clinic_id", [1, 2])
def test_refresh_retains_signed_workspace_scope_across_repeated_rotations(
    enrollment_db,
    read_only,
    host_clinic_id,
):
    db = enrollment_db
    old = sign_context(db, issue(db, read_only=read_only), read_only=read_only)
    for _ in range(3):
        rotated = auth.refresh.__wrapped__(
            request=request(),
            response=Response(),
            payload=RefreshTokenRequest(refresh_token=old),
            db=db,
            clinic=db.get(Clinic, host_clinic_id),
        )
        assert rotated["current_clinic_id"] == 1
        access = decode_token(rotated["access_token"])
        renewed = decode_refresh_token(rotated["refresh_token"])
        for claims in (access, renewed):
            assert claims.get("current_clinic_id") == 1
            assert claims.get("workspace_session") is True
            assert bool(claims.get("workspace_read_only")) is read_only
        assert old != rotated["refresh_token"]
        old = rotated["refresh_token"]


def test_refresh_cannot_move_an_ordinary_session_to_a_different_clinic(enrollment_db):
    db = enrollment_db
    old = sign_context(db, issue(db, workspace=False), workspace=False)
    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request(),
            response=Response(),
            payload=RefreshTokenRequest(refresh_token=old),
            db=db,
            clinic=db.get(Clinic, 2),
        )
    assert exc.value.status_code == 401


@pytest.mark.parametrize("host_clinic_id", [1, 2])
def test_refresh_rechecks_revoked_workspace_enrollment_without_changing_scope(
    enrollment_db, host_clinic_id
):
    db = enrollment_db
    old = sign_context(db, issue(db))
    db.query(Patient).filter_by(user_id=4, clinic_id=1).one().enrollment_status = "discharged"
    db.commit()
    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request(),
            response=Response(),
            payload=RefreshTokenRequest(refresh_token=old),
            db=db,
            clinic=db.get(Clinic, host_clinic_id),
        )
    assert exc.value.status_code == 403


def test_legacy_workspace_refresh_without_scope_requires_signin_not_identity_invention(
    enrollment_db,
):
    db = enrollment_db
    old = sign_context(db, issue(db), legacy=True)
    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request(),
            response=Response(),
            payload=RefreshTokenRequest(refresh_token=old),
            db=db,
            clinic=db.get(Clinic, 1),
        )
    assert exc.value.status_code == 401
