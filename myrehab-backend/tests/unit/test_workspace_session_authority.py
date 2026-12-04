"""Session origin cannot override current enrollment or membership authority.

Live reproduction: patient 4, clinic 1, production eac999c reported available
workspace context while all four patient-care reads refused missing enrollment.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import Response

from app.api import deps
from app.api.endpoints import auth
from app.core.security import create_access_token


class Query:
    def __init__(self, row):
        self.row = row

    def filter(self, *args):
        return self

    def join(self, *args):
        return self

    def order_by(self, *args):
        return self

    def first(self):
        return self.row


class AuthorityDB:
    def __init__(self, role, clinic_id, has_access):
        self.user = SimpleNamespace(id=4, role=role, is_active=True, preferred_language="ru")
        self.session = SimpleNamespace(
            id=7,
            user_id=4,
            revoked_at=None,
            is_active=True,
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
            last_seen_at=None,
        )
        self.clinic = SimpleNamespace(id=clinic_id, slug=f"clinic-{clinic_id}", is_active=True)
        self.grant = SimpleNamespace(id=10, clinic_id=clinic_id) if has_access else None

    def query(self, model):
        return Query(
            {"User": self.user, "UserSession": self.session, "Clinic": self.clinic}.get(
                getattr(model, "__name__", ""), self.grant
            )
        )

    def commit(self):
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["patient", "doctor", "clinic_admin", "nurse", "caregiver"])
@pytest.mark.parametrize("session_kind", ["ordinary", "workspace", "legacy_read_only"])
@pytest.mark.parametrize("has_access", [False, True])
async def test_session_origin_never_overrides_current_clinic_authority(
    role, session_kind, has_access
):
    db = AuthorityDB(role, clinic_id=1, has_access=has_access)
    claims = {"workspace_session": True} if session_kind == "workspace" else {}
    if session_kind == "legacy_read_only":
        claims = {"workspace_read_only": True}
    token = create_access_token(subject="4", role=role, sid="7", current_clinic_id=1, **claims)
    request = SimpleNamespace(url=SimpleNamespace(path="/api/session-context"))
    user = await deps.get_current_user(request=request, token=token, db=db, clinic=db.clinic)
    result = auth.session_context(
        request=SimpleNamespace(cookies={}),
        response=Response(),
        token=token,
        current_user=user,
        clinic=db.clinic,
    )
    assert result["workspace_context_available"] is has_access
    assert result["current_clinic_id"] == (1 if has_access else None)
    assert result["current_clinic_slug"] == ("clinic-1" if has_access else None)
    assert user.current_workspace_session is (session_kind != "ordinary")
    assert result["workspace_session"] is (session_kind == "workspace")
    assert result["workspace_read_only"] is (session_kind == "legacy_read_only")


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["patient", "doctor", "clinic_admin", "nurse", "caregiver"])
@pytest.mark.parametrize("read_only", [False, True])
async def test_signed_workspace_clinic_does_not_preserve_a_revoked_grant(role, read_only):
    db = AuthorityDB(role, clinic_id=22, has_access=True)
    host_clinic = SimpleNamespace(id=1, slug="host-clinic")
    token = create_access_token(
        subject="4",
        role=role,
        sid="7",
        current_clinic_id=22,
        workspace_read_only=read_only,
        workspace_session=True,
    )
    for has_access in (True, False, True):
        db.grant = SimpleNamespace(id=10, clinic_id=22) if has_access else None
        request = SimpleNamespace(url=SimpleNamespace(path="/api/session-context"))
        user = await deps.get_current_user(request=request, token=token, db=db, clinic=host_clinic)
        result = auth.session_context(
            request=SimpleNamespace(cookies={}),
            response=Response(),
            token=token,
            current_user=user,
            clinic=host_clinic,
        )
        assert user.current_clinic.id == 22
        assert result["workspace_context_available"] is has_access
        assert result["current_clinic_id"] == (22 if has_access else None)
        assert result["workspace_session"] is True
        assert result["workspace_read_only"] is read_only


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["admin", "gp"])
async def test_platform_and_territorial_roles_preserve_their_existing_access_policy(role):
    db = AuthorityDB(role, clinic_id=1, has_access=False)
    token = create_access_token(subject="4", role=role, sid="7", current_clinic_id=1)
    request = SimpleNamespace(url=SimpleNamespace(path="/api/session-context"))
    user = await deps.get_current_user(request=request, token=token, db=db, clinic=db.clinic)
    assert user.current_has_clinic_access is True
