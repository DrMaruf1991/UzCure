"""Apply resolved tenant identity to every PostgreSQL transaction.

Tenant scope is an integrity boundary, independent of feature-flag caches.
The request bridge covers authentication's already-open transaction and the
begin listener covers later transactions. SET LOCAL clears at transaction end,
so pooled connections cannot carry a previous request's clinic.

Trusted background/admin access and the strict-policy handling of requests
without a resolved clinic remain explicit below.
"""

from __future__ import annotations

import contextvars
import logging
from typing import Optional

from sqlalchemy import event, text

from app.db.rls import RLS_BYPASS_SETTING, RLS_SETTING, RLS_USER_SETTING

logger = logging.getLogger(__name__)

RLS_FLAG = "rls_tenant_isolation"


# THE RUNTIME DOES NOT ASK WHETHER THE POLICY IS STRICT (DA-5, E2-1, OM-33).
#
# It used to: `_strict_enabled()` read an environment variable or a feature-flag
# cache, and only a runtime that believed itself strict marked background
# sessions with the bypass setting. The policy, however, is whatever the
# migrations installed in the DATABASE, and the two could disagree: the
# `rls_strict` flag row never reached the API or worker process (its cache is
# loaded only by the seed process and two admin endpoints), and a policy
# installed strict while the runtime believed otherwise hid every
# plan_generation_jobs row from the dispatcher. The bypass setting is read only
# by the strict and context-guard policies; the permissive policy never reads
# it. So every session states what it is, always: a trusted system session sets
# the bypass, a web session never does unless an administrator's request asked
# for it. Whichever policy the database holds then decides correctly.


# Per-request clinic id. Set by resolve_clinic(); read by the after_begin event.
_current_clinic: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "rls_current_clinic", default=None
)
_current_user: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "rls_current_user", default=None
)


def set_current_clinic(clinic_id: Optional[int]) -> contextvars.Token:
    """Stash the current request's clinic id; returns a token for reset()."""
    return _current_clinic.set(clinic_id)


def reset_current_clinic(token: contextvars.Token) -> None:
    try:
        _current_clinic.reset(token)
    except (ValueError, LookupError):
        # Token from a different context (e.g. crossed threadpool boundary);
        # fall back to clearing the value.
        _current_clinic.set(None)


def get_current_clinic() -> Optional[int]:
    return _current_clinic.get()


def set_current_user(user_id: Optional[int]) -> contextvars.Token:
    return _current_user.set(user_id)


def reset_current_user(token: contextvars.Token) -> None:
    try:
        _current_user.reset(token)
    except (ValueError, LookupError):
        _current_user.set(None)


def get_current_user() -> Optional[int]:
    return _current_user.get()


# --- strict (fail-closed) support -------------------------------------------
#
# Under the strict policy an unset app.clinic_id denies everything instead of
# allowing everything, so every session that legitimately runs WITHOUT a single
# clinic must say so. There are roughly 35 such SessionLocal call sites —
# schedulers, seeds, maintenance scripts — and editing each one would mean that
# missing a single site silently breaks that job in production.
#
# Instead the web dependency marks its sessions as web-scoped. A session that is
# NOT web-scoped is by construction a background/seed/script session, i.e. a
# trusted system session, and gets bypass automatically. That covers all of them
# with no edits, and it fails in the safe direction: a NEW background job author
# who does nothing still works, while a web request that somehow lost its clinic
# is denied rather than shown every clinic.

_current_bypass: contextvars.ContextVar[bool] = contextvars.ContextVar("rls_bypass", default=False)
_web_scope: contextvars.ContextVar[bool] = contextvars.ContextVar("rls_web_scope", default=False)


def set_bypass_rls(enabled: bool) -> contextvars.Token:
    """Mark this context as a trusted cross-clinic caller (e.g. platform admin)."""
    return _current_bypass.set(bool(enabled))


def reset_bypass_rls(token: contextvars.Token) -> None:
    try:
        _current_bypass.reset(token)
    except (ValueError, LookupError):
        _current_bypass.set(False)


def set_web_scope(enabled: bool) -> contextvars.Token:
    """Mark this context as serving an HTTP request."""
    return _web_scope.set(bool(enabled))


def reset_web_scope(token: contextvars.Token) -> None:
    try:
        _web_scope.reset(token)
    except (ValueError, LookupError):
        _web_scope.set(False)


# THE WEB MARK LIVES ON THE SESSION (DA-5). `get_db` is a sync generator
# dependency, so FastAPI runs it in a threadpool context copy that is thrown
# away: a ContextVar set there was False in the route, in every later
# threadpool hop and in the after_begin listener, and a web transaction that
# began before its clinic was resolved was granted the system bypass. The
# session object is the one thing the dependency hands to everything after it.
WEB_SESSION_KEY = "rls_web_session"


def mark_web_session(session) -> None:  # noqa: ANN001
    """Declare `session` as serving an HTTP request (it is never a system session)."""
    session.info[WEB_SESSION_KEY] = True


def is_web_session(session) -> bool:  # noqa: ANN001
    """Whether `session` serves an HTTP request: marked by get_db, or opened in
    a context that set the web scope."""
    info = getattr(session, "info", None)
    return bool(isinstance(info, dict) and info.get(WEB_SESSION_KEY)) or _web_scope.get()


def get_bypass_rls() -> bool:
    return _current_bypass.get()


def get_web_scope() -> bool:
    return _web_scope.get()


def apply_rls_context_to_transaction(session) -> None:  # noqa: ANN001
    """Apply the current tenant/recipient identity to an already-open txn.

    Dependency resolution performs authentication and clinic lookups before it
    knows the final context, so SQLAlchemy's ``after_begin`` event has already
    fired. Without this bridge, the first endpoint query in that same
    transaction would run with unset GUCs.
    """
    # Lightweight dependency unit tests pass a sentinel instead of a Session;
    # production get_db always supplies the real SQLAlchemy object.
    if not hasattr(session, "get_bind"):
        return
    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        return
    clinic_id = _current_clinic.get()
    try:
        if _current_bypass.get():
            session.execute(text(f"SELECT set_config('{RLS_BYPASS_SETTING}', 'on', true)"))
            return
        if clinic_id is None:
            return
        # The transaction began before the clinic was known. Whatever it was
        # given then, from here it is scoped to this clinic only: a bypass left
        # set would keep cross-clinic visibility for the rest of it (DA-5).
        session.execute(text(f"SELECT set_config('{RLS_BYPASS_SETTING}', 'off', true)"))
        session.execute(
            text(f"SELECT set_config('{RLS_SETTING}', :clinic_id, true)"),
            {"clinic_id": str(int(clinic_id))},
        )
        user_id = _current_user.get()
        if user_id is not None:
            session.execute(
                text(f"SELECT set_config('{RLS_USER_SETTING}', :user_id, true)"),
                {"user_id": str(int(user_id))},
            )
    except Exception as exc:
        logger.warning("[RLS] failed to apply context to current transaction: %s", exc)
        raise


def install_rls_session_listener(session_factory) -> None:
    """Register the after_begin listener that sets app.clinic_id per transaction.

    Idempotent: guarded so repeated installs (tests, reload) don't stack.
    """
    if getattr(session_factory, "_rls_listener_installed", False):
        return

    @event.listens_for(session_factory, "after_begin")
    def _set_clinic_guc(session, transaction, connection):  # noqa: ANN001
        # Only Postgres understands SET LOCAL app.clinic_id; skip elsewhere
        # (e.g. SQLite in the fast test job).
        if connection.dialect.name != "postgresql":
            return
        clinic_id = _current_clinic.get()
        web = is_web_session(session)

        # A session with no clinic states which kind of session it is, whatever
        # policy the database holds (see the note above `_current_clinic`): the
        # permissive policy ignores the bypass setting, the strict and
        # context-guard policies read it.
        if clinic_id is None:
            if _current_bypass.get() or not web:
                # Explicit admin bypass, or a background/seed/script session.
                try:
                    connection.exec_driver_sql(f"SET LOCAL {RLS_BYPASS_SETTING} = 'on'")
                except Exception as exc:
                    logger.warning("[RLS] failed to set %s: %s", RLS_BYPASS_SETTING, exc)
            else:
                # A web request that reached the database without a clinic. Set
                # nothing: a strict policy denies, which is the entire point.
                logger.debug("[RLS] web session with no clinic context -> no bypass")
            return

        # THE TWO SETTINGS DO NOT FAIL THE SAME WAY, so they no longer share a
        # handler.
        #
        # Both were wrapped in one "never break the request over the GUC set"
        # except. For the USER setting that is right -- it scopes nothing on its
        # own. For the CLINIC setting it is a tenant leak: under the permissive
        # policy production runs, an UNSET app.clinic_id makes the policy read
        # `current_setting(...) IS NULL OR ...`, which matches EVERY row. So a
        # request that knew its clinic, tried to assert it, and failed carried
        # on reading every clinic's clinical data, announcing it only in a log
        # line nobody reads.
        #
        # A web request that has a tenant and cannot assert it must fail. A 500
        # is recoverable; serving another clinic's patients is not. Background,
        # seed and script sessions keep today's behaviour -- they are not
        # tenant-scoped, so breaking them buys no isolation.
        try:
            # Parameter binding is not allowed for SET; clinic_id is an int we
            # control (from resolve_clinic), so format it directly after an
            # int() guard to be safe against injection.
            cid = int(clinic_id)
            connection.exec_driver_sql(f"SET LOCAL app.clinic_id = {cid}")
        except Exception as exc:
            logger.error("[RLS] failed to set app.clinic_id=%r: %s", clinic_id, exc)
            if web:
                raise
            return

        try:
            user_id = _current_user.get()
            if user_id is not None:
                uid = int(user_id)
                connection.exec_driver_sql(f"SET LOCAL {RLS_USER_SETTING} = {uid}")
        except Exception as exc:
            # Not security-critical: the clinic scope above is already asserted,
            # and this setting narrows nothing by itself.
            logger.warning("[RLS] failed to set %s: %s", RLS_USER_SETTING, exc)

    session_factory._rls_listener_installed = True
