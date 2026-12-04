"""RLS Stage-2 tests: the per-request tenant-variable setter.

Verifies the after_begin listener on SessionLocal:
  * a resolved clinic always sets app.clinic_id, including with a disabled flag
  * no clinic in context        -> no SET LOCAL (system/non-request sessions)
  * SET LOCAL is transaction-scoped + the context resets per request (pool-safe)
  * combined with Stage-1 policies, a flag-ON request sees only its clinic's rows

Postgres-only (SET LOCAL + RLS); skipped on SQLite.
"""

import os

import pytest
from sqlalchemy import text

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="RLS session variable is a Postgres-only feature",
    ),
]

from app.db.database import SessionLocal
from app.db.rls_session import (
    RLS_FLAG,
    reset_current_clinic,
    reset_current_user,
    set_current_clinic,
    set_current_user,
)


@pytest.fixture(autouse=True)
def _clear_flag_and_ctx():
    """Each test controls the flag via env; always start clean and reset after."""
    os.environ.pop(f"FEATURE_FLAG_{RLS_FLAG.upper()}", None)
    tok = set_current_clinic(None)
    user_tok = set_current_user(None)
    yield
    reset_current_clinic(tok)
    reset_current_user(user_tok)
    os.environ.pop(f"FEATURE_FLAG_{RLS_FLAG.upper()}", None)


def _guc(session):
    return session.execute(text("SELECT current_setting('app.clinic_id', true)")).scalar()


def _user_guc(session):
    return session.execute(text("SELECT current_setting('app.user_id', true)")).scalar()


def test_disabled_legacy_flag_cannot_remove_resolved_clinic_scope():
    os.environ[f"FEATURE_FLAG_{RLS_FLAG.upper()}"] = "off"
    set_current_clinic(7)
    s = SessionLocal()
    try:
        assert _guc(s) == "7"
    finally:
        s.close()


def test_no_clinic_in_context_is_noop():
    os.environ[f"FEATURE_FLAG_{RLS_FLAG.upper()}"] = "on"
    set_current_clinic(None)  # system/non-request session
    s = SessionLocal()
    try:
        assert _guc(s) in (None, "")
    finally:
        s.close()


def test_flag_on_sets_variable():
    os.environ[f"FEATURE_FLAG_{RLS_FLAG.upper()}"] = "on"
    set_current_clinic(7)
    s = SessionLocal()
    try:
        assert _guc(s) == "7"
    finally:
        s.close()


def test_flag_on_sets_authenticated_recipient_with_clinic():
    os.environ[f"FEATURE_FLAG_{RLS_FLAG.upper()}"] = "on"
    set_current_clinic(7)
    set_current_user(91)
    s = SessionLocal()
    try:
        assert _guc(s) == "7"
        assert _user_guc(s) == "91"
    finally:
        s.close()


def test_transaction_scoped_and_pool_safe():
    os.environ[f"FEATURE_FLAG_{RLS_FLAG.upper()}"] = "on"
    set_current_clinic(7)
    s = SessionLocal()
    try:
        assert _guc(s) == "7"
        s.commit()  # ends txn -> SET LOCAL cleared
        set_current_clinic(None)  # request ended
        # a fresh transaction on the same session must not carry clinic 7
        assert _guc(s) in (None, "")
    finally:
        s.close()


def test_end_to_end_isolation_with_policies():
    """Flag ON + Stage-1 policies: a clinic-scoped session sees only its rows.

    Uses the app's SessionLocal (which carries the listener). The test DB schema
    already has rehab_plans with the clinic_isolation policy (applied by the
    conftest parity hook). NOTE: the test DB connects as a superuser, which
    bypasses RLS — so this asserts the SET LOCAL *fires* (the value is set);
    enforcement-as-a-non-superuser is covered in test_rls_tenant_isolation.py.
    """
    os.environ[f"FEATURE_FLAG_{RLS_FLAG.upper()}"] = "on"
    set_current_clinic(3)
    s = SessionLocal()
    try:
        assert _guc(s) == "3"
    finally:
        s.close()
