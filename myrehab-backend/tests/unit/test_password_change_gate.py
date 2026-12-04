from types import SimpleNamespace

import pytest

from app.api import deps
from app.core.exception_handler import AppException
from app.core.security import create_access_token
from tests.unit.test_workspace_session_authority import AuthorityDB


def test_everything_but_auth_waits_for_the_password_change():
    user = SimpleNamespace(must_change_password=True)
    with pytest.raises(AppException) as exc:
        deps.enforce_password_change(user, "/api/doctor/today")
    assert exc.value.status_code == 403
    assert exc.value.code == "PASSWORD_CHANGE_REQUIRED"
    deps.enforce_password_change(user, "/api/auth/password/change")


def test_ordinary_users_are_not_gated():
    deps.enforce_password_change(SimpleNamespace(must_change_password=False), "/api/doctor/today")


@pytest.mark.asyncio
@pytest.mark.parametrize("path,refused", [
    ("/api/doctor/today", True),
    ("/api/clinic/doctors", True),
    ("/api/eb-feed/specialties", True),
    ("/api/authx", True),
    ("/api/auth/password/change", False),
    ("/api/auth/me", False),
])
async def test_get_current_user_applies_the_gate(path, refused):
    """Through the real dependency every protected route resolves the user with."""
    db = AuthorityDB("doctor", clinic_id=1, has_access=True)
    db.user.must_change_password = True
    token = create_access_token(subject="4", role="doctor", sid="7", current_clinic_id=1)
    request = SimpleNamespace(url=SimpleNamespace(path=path))

    if refused:
        with pytest.raises(AppException) as exc:
            await deps.get_current_user(request=request, token=token, db=db, clinic=db.clinic)
        assert (exc.value.status_code, exc.value.code) == (403, "PASSWORD_CHANGE_REQUIRED")
    else:
        assert await deps.get_current_user(request=request, token=token, db=db, clinic=db.clinic) is db.user
