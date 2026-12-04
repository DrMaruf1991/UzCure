"""Tests for the platform-admin RLS bypass in get_current_clinic_id.

The RLS enforcement var (app.clinic_id) is set per request by
get_current_clinic_id -> set_current_clinic. Platform admins (role "admin") must
be exempted so they stay allow-all across clinics under enforcement (matching
their existing app-layer cross-clinic access); every other role — including the
clinic-scoped clinic_admin — must remain scoped.

These call get_current_clinic_id directly with fakes and spy on
set_current_clinic; the membership-enforcement flag is stubbed off so the
function simply resolves and returns.
"""

from types import SimpleNamespace

import pytest

import app.db.rls_session as rls_session
import app.services.feature_flags as feature_flags
from app.api.deps.tenant import get_current_clinic_id


class _Clinic:
    id = 42


@pytest.fixture
def spy(monkeypatch):
    calls = []
    monkeypatch.setattr(rls_session, "set_current_clinic", lambda cid: calls.append(cid))
    monkeypatch.setattr(rls_session, "set_current_user", lambda uid: None)
    monkeypatch.setattr(rls_session, "set_bypass_rls", lambda enabled: None)
    monkeypatch.setattr(rls_session, "apply_rls_context_to_transaction", lambda db: None)
    # Membership-enforcement flag OFF: get_current_clinic_id just resolves + returns.
    monkeypatch.setattr(feature_flags, "is_enabled", lambda *a, **k: False)
    return calls


def _call(role):
    user = None if role is None else SimpleNamespace(role=role, id=7)
    return get_current_clinic_id(clinic=_Clinic(), db=object(), current_user=user)


def test_platform_admin_is_allow_all(spy):
    rid = _call("admin")
    assert rid == 42
    assert spy == [], "platform admin must NOT set app.clinic_id (stays allow-all under RLS)"


def test_doctor_is_clinic_scoped(spy):
    rid = _call("doctor")
    assert rid == 42
    assert spy == [42]


def test_clinic_admin_is_clinic_scoped(spy):
    # clinic_admin is clinic-scoped — must NOT be bypassed like the platform admin.
    rid = _call("clinic_admin")
    assert rid == 42
    assert spy == [42]


def test_unauthenticated_is_clinic_scoped(spy):
    rid = _call(None)
    assert rid == 42
    assert spy == [42]


@pytest.mark.parametrize("role", ["patient", "nurse", "caregiver"])
def test_other_roles_are_clinic_scoped(spy, role):
    rid = _call(role)
    assert rid == 42
    assert spy == [42]
