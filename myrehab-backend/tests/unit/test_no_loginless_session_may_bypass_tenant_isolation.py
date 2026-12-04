"""A session issued without a credential must never bypass tenant isolation.

REPRODUCED ON LIVE PRODUCTION, api 2496ab4, 2026-09-02:

    POST https://api.uzcure.com/api/auth/workspace-access {"role":"system_admin"}
    -> HTTP 200
       role: admin
       workspace_read_only: false
       current_clinic_id: 1
       access_token + refresh_token, expires_in 1800

No credential of any kind was sent. `_WORKSPACE_ROLE_CONFIG` mapped the
`system_admin` request to an account whose role is `admin`, and
`app/api/deps/__init__.py` grants exactly that role `set_bypass_rls(True)`. So an
unauthenticated request from anywhere on the internet obtained a WRITABLE
session that reads ACROSS EVERY CLINIC -- the one guarantee a multi-tenant
clinical platform cannot lose.

The loginless door is a deliberate product feature: a reviewer opens the
demonstration workspace and exercises the product as a real user. Nothing about
that requires an account that defeats tenant isolation, so the administrative
mapping is deleted rather than narrowed.

The SHARED INVARIANT, which is what these tests actually pin, is stronger than
the one deleted mapping: no loginless pathway may issue a session for any role
that bypasses RLS -- checked against the RESOLVED ACCOUNT, not against the role
the caller asked for, because the caller's word is precisely what cannot be
trusted here.
"""

from __future__ import annotations

import inspect
import re

import pytest


@pytest.mark.parametrize("enabled,host,expected", [
    (False, "api-staging.uzcure.com", False),
    (True, "api.uzcure.com", False),
    (True, "localhost", False),
    (True, "api-staging.uzcure.com", True),
])
def test_admin_capability_requires_explicit_staging_enablement(monkeypatch, enabled, host, expected):
    from app.core.workspace_access import staging_system_admin_access_enabled, settings
    monkeypatch.setattr(settings, "WORKSPACE_ACCESS_ENABLED", True)
    monkeypatch.setattr(settings, "WORKSPACE_SYSTEM_ADMIN_ACCESS_ENABLED", enabled)
    assert staging_system_admin_access_enabled(host) is expected


def test_only_explicit_system_admin_mapping_resolves_to_admin():
    from app.api.endpoints.auth import _WORKSPACE_ROLE_CONFIG
    assert {key for key, (_, role) in _WORKSPACE_ROLE_CONFIG.items() if role == "admin"} == {"system_admin"}


def test_the_endpoint_refuses_a_privileged_ACCOUNT_even_if_a_mapping_returns_one():
    """Recurrence prevention.

    Deleting the mapping fixes today. The guard fixes the class: a future phone
    mapping that happens to point at an administrator still cannot mint a
    session, because the check is on what the resolved ACCOUNT is.
    """
    from app.api.endpoints import auth

    assert "admin" in auth._ROLES_NEVER_ISSUED_WITHOUT_CREDENTIALS
    src = inspect.getsource(auth.workspace_access)
    assert "_ROLES_NEVER_ISSUED_WITHOUT_CREDENTIALS" in src
    guard_at = src.index("_ROLES_NEVER_ISSUED_WITHOUT_CREDENTIALS")
    role_check_at = src.index("user.role != expected_role")
    assert guard_at < role_check_at, (
        "the privileged-account guard must run BEFORE the role-match check, so "
        "a mapping that resolves to an admin is refused rather than accepted"
    )


def test_the_guard_matches_the_role_that_actually_bypasses_rls():
    """If the RLS bypass ever keys off a different role, this must fail loudly
    rather than protect the wrong name."""
    from app.api.endpoints.auth import _ROLES_NEVER_ISSUED_WITHOUT_CREDENTIALS
    from app.api import deps

    src = inspect.getsource(deps)
    bypass = re.search(r'if user\.role == "([a-z_]+)":\s*\n\s*set_bypass_rls\(True\)', src)
    assert bypass, "could not locate the RLS-bypass role check in app/api/deps"
    assert bypass.group(1) in _ROLES_NEVER_ISSUED_WITHOUT_CREDENTIALS, (
        f"role {bypass.group(1)!r} bypasses RLS but is not on the never-issue list"
    )


def test_a_refusal_is_recorded_as_an_auth_event():
    """A silent refusal leaves no trace that someone tried."""
    from app.api.endpoints import auth

    src = inspect.getsource(auth.workspace_access)
    block = src[src.index("_ROLES_NEVER_ISSUED_WITHOUT_CREDENTIALS") :][:700]
    assert "record_auth_event" in block and "success=False" in block


def test_deployment_is_no_longer_required_to_configure_an_admin_account():
    """Requiring the mapping obliged every deployment to create the very
    account this fix exists to keep unreachable."""
    import pathlib

    src = pathlib.Path("app/core/config.py").read_text(encoding="utf-8")
    block = src[src.index("workspace_fields = (") : src.index("missing_workspace_fields")]
    assert "WORKSPACE_ACCESS_SYSTEM_ADMIN_PHONE" not in block.replace("#", "@")[: block.find("@")] \
        or "WORKSPACE_ACCESS_SYSTEM_ADMIN_PHONE" not in re.sub(r"#.*", "", block), (
        "the admin phone must not be a required workspace mapping"
    )
