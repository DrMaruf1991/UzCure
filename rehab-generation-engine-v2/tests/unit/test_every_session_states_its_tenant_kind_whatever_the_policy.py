"""DA-5, E2-1, OM-33, H2-3.2: a session states what it is, whatever policy is installed.

Three defects with one root: the runtime decided how to mark a database session
from its own belief about the policy (an environment variable or a feature-flag
cache), and from a ContextVar that a sync dependency set in a discarded context.

* DA-5: `get_db` set the web-scope ContextVar inside the threadpool copy FastAPI
  runs a sync generator dependency in. The route and the after_begin listener
  saw False, so under a strict policy a web transaction that began before its
  clinic was resolved was granted the system bypass, and the bridge that later
  set the clinic never cleared it.
* OM-33 / H2-3.2: a background session got the bypass only when the RUNTIME
  believed the policy strict. A policy installed strict while the runtime
  believed otherwise hid every plan_generation_jobs row from the dispatcher.
* E2-1: the `rls_strict` flag row never reached the API or worker process, and a
  rollout below 100 % made the answer random per call.

Driven through a real FastAPI route with the real `get_db` dependency and the
after_begin listener installed on the real SessionLocal; the connection is a
recorder standing in for PostgreSQL (the listener is a no-op on SQLite).
"""

from __future__ import annotations

import types

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.db import rls
from app.db.database import SessionLocal, get_db
from app.db.rls_session import (
    apply_rls_context_to_transaction,
    reset_current_clinic,
    set_current_clinic,
)
from app.services import feature_flags


class _PgConn:
    def __init__(self):
        self.dialect = types.SimpleNamespace(name="postgresql")
        self.statements: list[str] = []

    def exec_driver_sql(self, sql):
        self.statements.append(sql)


class _PgSession:
    """What apply_rls_context_to_transaction needs from a PostgreSQL session."""

    def __init__(self):
        self.statements: list[str] = []

    def get_bind(self):
        return types.SimpleNamespace(dialect=types.SimpleNamespace(name="postgresql"))

    def execute(self, clause, params=None):
        self.statements.append(str(clause))


def _begin(session) -> list[str]:
    """Fire the after_begin listeners SessionLocal installs, as a transaction would."""
    conn = _PgConn()
    session.dispatch.after_begin(session, None, conn)
    return conn.statements


def _bypassed(statements) -> bool:
    return any(rls.RLS_BYPASS_SETTING in s and "'on'" in s for s in statements)


@pytest.fixture
def strict_env(monkeypatch):
    monkeypatch.setenv("FEATURE_FLAG_RLS_STRICT", "true")


@pytest.fixture
def permissive_env(monkeypatch):
    monkeypatch.delenv("FEATURE_FLAG_RLS_STRICT", raising=False)
    monkeypatch.delenv("API_DATABASE_CONTEXT_GUARD", raising=False)


def _app(handler):
    app = FastAPI()
    app.get("/probe")(handler)
    return TestClient(app)


@pytest.mark.parametrize("route_kind", ["sync", "async"])
def test_a_web_request_without_a_clinic_is_never_granted_the_system_bypass(strict_env, route_kind):
    seen: dict[str, list[str]] = {}

    if route_kind == "sync":
        def handler(db=Depends(get_db)):
            seen["statements"] = _begin(db)
            return {}
    else:
        async def handler(db=Depends(get_db)):
            seen["statements"] = _begin(db)
            return {}

    assert _app(handler).get("/probe").status_code == 200
    assert not _bypassed(seen["statements"]), (
        "a web transaction without a clinic was given app.bypass_rls = on: "
        "under the strict policy it reads every clinic"
    )


def test_a_background_session_is_a_system_session_whatever_the_runtime_believes(permissive_env):
    """The dispatcher's session: the database may hold a strict policy the
    runtime does not know about; without the bypass it sees no job."""
    with SessionLocal() as db:
        assert _bypassed(_begin(db)), (
            "a background session without a clinic did not state the bypass; "
            "under a strict policy the dispatcher sees no plan_generation_jobs row"
        )


def test_the_tenant_bridge_withdraws_any_bypass_once_the_clinic_is_known():
    session = _PgSession()
    token = set_current_clinic(7)
    try:
        apply_rls_context_to_transaction(session)
    finally:
        reset_current_clinic(token)
    assert any(rls.RLS_BYPASS_SETTING in s and "'off'" in s for s in session.statements), (
        "the clinic was asserted but a bypass granted at transaction begin stays in force"
    )
    assert any(rls.RLS_SETTING in s for s in session.statements)


def test_the_strict_policy_answer_is_not_a_cached_feature_flag(permissive_env, monkeypatch):
    """E2-1: the flag row reached no runtime process and a partial rollout made
    the answer random per call. The migrations' answer is the environment's."""
    monkeypatch.setattr(feature_flags, "_flag_cache", {
        rls.RLS_STRICT_FLAG: feature_flags._FlagSnapshot(rls.RLS_STRICT_FLAG, True, 50.0, None, None),
    })
    answers = {rls.strict_rls_enabled() for _ in range(64)}
    assert answers == {False}, f"strict_rls_enabled answered {answers} with the environment unset"
    monkeypatch.setenv("FEATURE_FLAG_RLS_STRICT", "true")
    assert rls.strict_rls_enabled() is True

