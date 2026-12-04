from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.deps import require_clinic_admin
from app.api.deps.tenant import get_current_clinic_id, get_optional_current_user, resolve_clinic
from app.core.config import settings
from app.core.security import create_access_token, create_refresh_token
from app.db.database import get_db
from app.main import app
from app.models.clinic import Clinic
from app.models.user import User


class _Query:
    def __init__(self, row):
        self.row = row

    def filter(self, *conditions):
        return self

    def order_by(self, *columns):
        return self

    def first(self):
        return self.row


class _DB:
    def __init__(self, user, session, clinic=None, membership=None):
        self.user = user
        self.session = session
        self.clinic = clinic
        self.membership = membership

    def query(self, model):
        if model is Clinic:
            return _Query(self.clinic)
        if model is User:
            return _Query(self.user)
        if getattr(model, "__name__", "") == "UserSession":
            return _Query(self.session)
        if getattr(model, "__name__", "") == "DoctorClinicMembership":
            return _Query(self.membership)
        return _Query(None)

    def commit(self):
        return None


def _assert_no_store(response):
    assert response.headers["Cache-Control"] == "private, no-store, max-age=0, must-revalidate"
    assert response.headers["Pragma"] == "no-cache"
    assert response.headers["Expires"] == "0"


@pytest.fixture()
def context_client():
    user = SimpleNamespace(
        id=1,
        role="admin",
        is_active=True,
        preferred_language="uz",
    )
    session = SimpleNamespace(
        id=7,
        user_id=1,
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        last_seen_at=None,
    )
    clinic = SimpleNamespace(id=3, slug="default", name="Default")
    db = _DB(user, session)

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[resolve_clinic] = lambda: clinic
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


@pytest.mark.parametrize("transport", ["bearer", "mr_at", "legacy_cookie"])
def test_refresh_token_rejected_through_every_web_transport(context_client, transport):
    token, _, _ = create_refresh_token(subject="1", role="admin", sid="7")
    kwargs = {}
    if transport == "bearer":
        kwargs["headers"] = {"Authorization": f"Bearer {token}"}
    elif transport == "mr_at":
        kwargs["cookies"] = {settings.COOKIE_NAME_ACCESS: token}
    else:
        kwargs["cookies"] = {"access_token": token}

    response = context_client.get("/api/auth/session-context", **kwargs)
    assert response.status_code == 401
    _assert_no_store(response)


@pytest.mark.parametrize("transport", ["bearer", "mr_at", "legacy_cookie"])
def test_valid_access_token_returns_exact_phi_free_contract(context_client, transport):
    token = create_access_token(subject="1", role="admin", sid="7", current_clinic_id=3)
    kwargs = {}
    if transport == "bearer":
        kwargs["headers"] = {"Authorization": f"Bearer {token}"}
    elif transport == "mr_at":
        kwargs["cookies"] = {settings.COOKIE_NAME_ACCESS: token}
    else:
        kwargs["cookies"] = {"access_token": token}

    response = context_client.get("/api/auth/session-context", **kwargs)
    assert response.status_code == 200
    _assert_no_store(response)
    assert set(response.json()) == {
        "authenticated",
        "user_id",
        "role",
        "current_clinic_id",
        "current_clinic_slug",
        "workspace_context_available",
        "workspace_read_only",
        # Whether this session came from the credential-free "explore a
        # workspace" path. A boolean about the session itself, carrying no PHI,
        # which the client needs in order to mark demonstration data on screen.
        "workspace_session",
        # A doctor who has not chosen a specialty yet (ADD-SPEC-005). A boolean about the
        # session's owner, carrying no PHI; the client shows the selection step first.
        "specialty_required",
        "csrf_token",
        "preferred_language",
        "access_expires_at",
    }
    assert response.json()["workspace_read_only"] is False


def test_cookie_session_context_returns_a_csrf_token_for_a_fresh_browser_tab(context_client):
    token = create_access_token(subject="1", role="admin", sid="7", current_clinic_id=3)

    response = context_client.get(
        "/api/auth/session-context",
        cookies={settings.COOKIE_NAME_ACCESS: token},
    )

    assert response.status_code == 200
    csrf_token = response.json().get("csrf_token")
    assert isinstance(csrf_token, str) and csrf_token
    assert context_client.cookies.get(settings.CSRF_COOKIE_NAME) == csrf_token


def test_trailing_slash_not_found_is_not_cacheable(context_client):
    response = context_client.get("/api/auth/session-context/", follow_redirects=False)
    assert response.status_code == 404
    _assert_no_store(response)


def test_missing_auth_is_401_even_without_a_tenant_context(context_client):
    response = context_client.get("/api/auth/session-context")
    assert response.status_code == 401
    _assert_no_store(response)


def test_non_workspace_token_rejects_cross_clinic_context(context_client):
    token = create_access_token(subject="1", role="doctor", sid="7", current_clinic_id=22)

    response = context_client.get(
        "/api/auth/session-context", cookies={settings.COOKIE_NAME_ACCESS: token}
    )

    assert response.status_code == 401
    assert (
        response.json()["error"]["message"]
        == "Token clinic context does not match the current domain clinic"
    )
    _assert_no_store(response)


def test_workspace_read_only_token_carries_its_signed_clinic_across_preview_host():
    user = SimpleNamespace(
        id=1,
        role="doctor",
        is_active=True,
        preferred_language="en",
    )
    session = SimpleNamespace(
        id=7,
        user_id=1,
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        last_seen_at=None,
    )
    api_host_clinic = SimpleNamespace(id=3, slug="default", name="Default")
    token_clinic = SimpleNamespace(id=22, slug="qa", name="QA", is_active=True)
    db = _DB(user, session, clinic=token_clinic, membership=SimpleNamespace(id=1))

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[resolve_clinic] = lambda: api_host_clinic
    token = create_access_token(
        subject="1",
        role="doctor",
        sid="7",
        current_clinic_id=22,
        workspace_read_only=True,
    )
    try:
        with TestClient(app) as client:
            response = client.get(
                "/api/auth/session-context", cookies={settings.COOKIE_NAME_ACCESS: token}
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["current_clinic_id"] == 22
    assert response.json()["current_clinic_slug"] == "qa"
    assert response.json()["workspace_read_only"] is True
    _assert_no_store(response)


def test_workspace_read_only_token_clinic_flows_into_clinic_scoped_dependencies():
    user = SimpleNamespace(
        id=1,
        role="patient",
        is_active=True,
        preferred_language="en",
    )
    session = SimpleNamespace(
        id=7,
        user_id=1,
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        last_seen_at=None,
    )
    api_host_clinic = SimpleNamespace(id=3, slug="default", name="Default")
    token_clinic = SimpleNamespace(id=22, slug="qa", name="QA", is_active=True)
    db = _DB(user, session, clinic=token_clinic)
    token = create_access_token(
        subject="1",
        role="patient",
        sid="7",
        current_clinic_id=22,
        workspace_read_only=True,
    )

    class Request:
        cookies = {settings.COOKIE_NAME_ACCESS: token}
        headers = {}

    current_user = get_optional_current_user(Request(), db)

    assert get_current_clinic_id(api_host_clinic, db, current_user) == 22


@pytest.mark.asyncio
async def test_workspace_read_only_clinic_admin_gate_uses_signed_clinic_membership(monkeypatch):
    api_host_clinic = SimpleNamespace(id=3, slug="default", name="Default")
    token_clinic = SimpleNamespace(id=22, slug="qa", name="QA", is_active=True)
    current_user = SimpleNamespace(
        id=2,
        role="clinic_admin",
        is_active=True,
        current_workspace_read_only=True,
        current_clinic=token_clinic,
    )
    seen = {}

    def capture_access_context(db, user, clinic, require_access=False):
        seen["clinic_id"] = clinic.id
        seen["require_access"] = require_access
        return {
            "has_access": True,
            "patient_enrollment": None,
            "doctor_membership": None,
            "clinic_admin_membership": object(),
        }

    import app.api.deps as deps

    monkeypatch.setattr(deps, "build_user_clinic_access_context", capture_access_context)

    checker = require_clinic_admin()
    result = await checker(current_user=current_user, db=object(), clinic=api_host_clinic)

    assert result is current_user
    assert seen == {"clinic_id": 22, "require_access": True}


def test_writable_workspace_session_still_carries_its_signed_clinic():
    """Clinic carrying must not depend on the session being read-only.

    Regression, observed live. `workspace_read_only` used to mean two things at
    once: "may not write" AND "trust the clinic signed into this token over the
    one the request host resolves to". When reviewer workspaces became ordinary
    writable sessions the claim stopped being minted, and with it went the
    clinic carrying — so doctor, clinic_admin and patient (the three roles bound
    to the `qa` clinic) answered 401 on every request:

        GET /api/inbox/summary -> 401
        {"code": "UNAUTHORIZED",
         "message": "Token clinic context does not match the current domain clinic"}

    while gp, nurse, caregiver and system_admin (bound to the default clinic,
    so no mismatch to resolve) kept working. The two facts are separate claims
    now; this asserts the writable half, and the read-only test above still
    asserts the other.
    """
    user = SimpleNamespace(id=1, role="doctor", is_active=True, preferred_language="en")
    session = SimpleNamespace(
        id=7,
        user_id=1,
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        last_seen_at=None,
    )
    api_host_clinic = SimpleNamespace(id=3, slug="default", name="Default")
    token_clinic = SimpleNamespace(id=22, slug="qa", name="QA", is_active=True)
    db = _DB(user, session, clinic=token_clinic, membership=SimpleNamespace(id=1))

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[resolve_clinic] = lambda: api_host_clinic
    token = create_access_token(
        subject="1",
        role="doctor",
        sid="7",
        current_clinic_id=22,
        workspace_session=True,
    )
    try:
        with TestClient(app) as client:
            response = client.get(
                "/api/auth/session-context", cookies={settings.COOKIE_NAME_ACCESS: token}
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200, (
        "a writable workspace session lost its signed clinic and was rejected"
    )
    assert response.json()["current_clinic_id"] == 22
    assert response.json()["current_clinic_slug"] == "qa"
    assert response.json()["workspace_read_only"] is False, (
        "the session must be writable — carrying a clinic must not re-impose read-only"
    )


@pytest.mark.asyncio
async def test_writable_workspace_clinic_admin_gate_uses_signed_clinic_membership(monkeypatch):
    """The writable half of the test above.

    A reviewer clinic_admin is bound to the `qa` clinic they administer, while
    the API host resolves the default clinic. The membership gate must run
    against the clinic they actually administer; otherwise a writable reviewer
    clinic_admin is checked against a clinic they have nothing to do with and is
    refused.
    """
    api_host_clinic = SimpleNamespace(id=3, slug="default", name="Default")
    token_clinic = SimpleNamespace(id=22, slug="qa", name="QA", is_active=True)
    current_user = SimpleNamespace(
        id=2,
        role="clinic_admin",
        is_active=True,
        current_workspace_read_only=False,
        current_workspace_session=True,
        current_clinic=token_clinic,
    )
    seen = {}

    def capture_access_context(db, user, clinic, require_access=False):
        seen["clinic_id"] = clinic.id
        seen["require_access"] = require_access
        return {
            "has_access": True,
            "patient_enrollment": None,
            "doctor_membership": None,
            "clinic_admin_membership": object(),
        }

    import app.api.deps as deps

    monkeypatch.setattr(deps, "build_user_clinic_access_context", capture_access_context)

    checker = require_clinic_admin()
    result = await checker(current_user=current_user, db=object(), clinic=api_host_clinic)

    assert result is current_user
    assert seen == {"clinic_id": 22, "require_access": True}


def test_writable_workspace_session_scopes_clinic_id_dependency():
    """get_current_clinic_id must honour the workspace clinic too.

    This is the sibling that was missed. get_current_user was taught to prefer a
    workspace session's signed clinic, but get_current_clinic_id lives in
    deps/tenant.py and kept testing `current_workspace_read_only` alone. Every
    endpoint declaring `clinic_id: int = Depends(get_current_clinic_id)` was
    therefore scoped to the API host's default clinic instead of the doctor's.

    Observed: /doctor-patient/my returned list[0] for a doctor who has patients,
    so the plan composer rendered its "no patients yet" state and four composer
    contract tests failed on a heading that was never going to appear.

    Asserted at the dependency, because that is the layer the endpoints share.
    """
    from app.api.deps.tenant import get_current_clinic_id

    api_host_clinic = SimpleNamespace(id=3, slug="default", name="Default")
    token_clinic = SimpleNamespace(id=22, slug="qa", name="QA", is_active=True)
    workspace_user = SimpleNamespace(
        id=1,
        role="doctor",
        is_active=True,
        current_workspace_read_only=False,
        current_workspace_session=True,
        current_clinic=token_clinic,
    )

    resolved = get_current_clinic_id(
        clinic=api_host_clinic,
        db=_DB(workspace_user, None, clinic=token_clinic),
        current_user=workspace_user,
    )
    assert resolved == 22, (
        f"clinic_id resolved to {resolved}; a writable workspace session must be "
        f"scoped to its own signed clinic, not the API host's default"
    )


def test_workspace_session_flag_reflects_how_the_session_was_opened(context_client):
    """The flag has to distinguish a demonstration entrant from a real clinician.

    The screen uses it to say "this is demonstration data". If it were true for
    an ordinary signed-in doctor, their own patients would be labelled
    demonstration data; if false for a workspace entrant, the demonstration
    tenant's plain patient names and drug regimens would keep passing as real.
    Both directions are asserted for that reason.

    workspace_context_available is deliberately not reused for this: it is
    has_clinic_access, and true for real clinicians too.
    """
    ordinary = create_access_token(subject="1", role="doctor", sid="7", current_clinic_id=3)
    response = context_client.get(
        "/api/auth/session-context", headers={"Authorization": f"Bearer {ordinary}"}
    )
    assert response.status_code == 200
    assert response.json()["workspace_session"] is False, (
        "A credentialed session must not be marked as a demonstration workspace."
    )

    explored = create_access_token(
        subject="1", role="doctor", sid="8", current_clinic_id=3, workspace_session=True
    )
    response = context_client.get(
        "/api/auth/session-context", headers={"Authorization": f"Bearer {explored}"}
    )
    assert response.status_code == 200
    assert response.json()["workspace_session"] is True, (
        "A session opened from the public explore buttons must be marked as one."
    )
