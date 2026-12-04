"""A web request that cannot assert its tenant must fail, not widen.

`SET LOCAL app.clinic_id` was wrapped in a handler that logged a warning and let
the request continue. Under the PERMISSIVE policy production runs, the tenant
predicate is `current_setting('app.clinic_id', true) IS NULL OR clinic_id = ...`
-- so an unset GUC matches EVERY row. A request that knew its clinic, tried to
assert it, and failed therefore carried on reading every clinic's clinical data,
and said so only in a log line.

The listener is captured out of `install_rls_session_listener` and executed, so
these assert on the decision the database would actually be given.
"""

from __future__ import annotations

import types

import pytest

import app.db.rls_session as rls


def _capture_listener():
    captured = {}

    class _FakeEvent:
        @staticmethod
        def listens_for(target, name):
            def deco(fn):
                captured[name] = fn
                return fn
            return deco

    original = rls.event
    rls.event = _FakeEvent
    try:
        rls.install_rls_session_listener(types.SimpleNamespace())
    finally:
        rls.event = original
    return captured["after_begin"]


class _Conn:
    """Records the SET LOCAL statements, and can fail on a chosen one."""

    def __init__(self, fail_on=None):
        self.dialect = types.SimpleNamespace(name="postgresql")
        self.statements = []
        self.fail_on = fail_on

    def exec_driver_sql(self, sql):
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("connection lost")
        self.statements.append(sql)


@pytest.fixture
def listener():
    return _capture_listener()


@pytest.fixture
def ctx():
    """Set the real ContextVars and always reset them.

    They cannot be monkeypatched -- `ContextVar.get` is read-only -- and going
    through `.set()` is truer anyway: it is how the request middleware populates
    them, so the listener sees exactly the state production gives it.
    """

    tokens = []

    def _set(*, clinic=None, web=False, user=None):
        # Resolved clinic identity must always be asserted for this context.
        tokens.append((rls._current_clinic, rls._current_clinic.set(clinic)))
        tokens.append((rls._web_scope, rls._web_scope.set(web)))
        tokens.append((rls._current_user, rls._current_user.set(user)))

    yield _set
    for var, token in reversed(tokens):
        var.reset(token)


def test_a_web_request_that_cannot_assert_its_clinic_fails(listener, ctx, monkeypatch):
    monkeypatch.setattr(rls, "_strict_enabled", lambda: False)
    ctx(clinic=7, web=True)

    conn = _Conn(fail_on="app.clinic_id")
    with pytest.raises(Exception):
        listener(None, None, conn)

    assert not any("app.clinic_id" in s for s in conn.statements), (
        "the request proceeded with no clinic asserted -> reads every clinic"
    )


def test_a_background_session_still_survives_the_same_failure(listener, ctx, monkeypatch):
    """Scripts and seeds are not tenant-scoped; breaking them buys no isolation."""
    monkeypatch.setattr(rls, "_strict_enabled", lambda: False)
    ctx(clinic=7, web=False)

    conn = _Conn(fail_on="app.clinic_id")
    listener(None, None, conn)          # must NOT raise


def test_the_user_setting_failing_does_not_break_the_request(listener, ctx, monkeypatch):
    """The clinic scope is already asserted; this setting narrows nothing."""
    monkeypatch.setattr(rls, "_strict_enabled", lambda: False)
    ctx(clinic=7, web=True, user=99)

    conn = _Conn(fail_on=rls.RLS_USER_SETTING)
    listener(None, None, conn)          # must NOT raise

    assert any("app.clinic_id = 7" in s for s in conn.statements), (
        "the clinic scope must still have been asserted"
    )
