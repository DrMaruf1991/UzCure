"""get_current_user does its database work off the event loop and writes the
session row at most once a minute (durability review F1)."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import deps
from app.core.security import create_access_token
from app.db import rls_session
from tests.unit.test_workspace_session_authority import AuthorityDB


def _request():
    return SimpleNamespace(url=SimpleNamespace(path="/api/plans/jobs/job-1"))


def _token():
    return create_access_token(subject="4", role="doctor", sid="7", current_clinic_id=1)


@pytest.mark.asyncio
async def test_the_auth_dependency_never_queries_on_the_event_loop_thread():
    loop_thread = threading.get_ident()
    db = AuthorityDB("doctor", clinic_id=1, has_access=True)
    threads: list[int] = []
    original_query = db.query

    def recording_query(model):
        threads.append(threading.get_ident())
        return original_query(model)

    db.query = recording_query
    user = await deps.get_current_user(request=_request(), token=_token(), db=db, clinic=db.clinic)
    assert user is db.user
    assert threads, "the dependency must still read the user and the session"
    assert loop_thread not in threads, "a query ran on the event loop thread"


@pytest.mark.asyncio
async def test_a_session_stamped_within_the_last_minute_is_not_written_again():
    db = AuthorityDB("doctor", clinic_id=1, has_access=True)
    commits: list[bool] = []
    db.commit = lambda: commits.append(True)

    db.session.last_seen_at = datetime.now(timezone.utc) - timedelta(seconds=30)
    await deps.get_current_user(request=_request(), token=_token(), db=db, clinic=db.clinic)
    assert commits == [], "a two-second poll must not write the session row"

    db.session.last_seen_at = datetime.now(timezone.utc) - timedelta(seconds=61)
    await deps.get_current_user(request=_request(), token=_token(), db=db, clinic=db.clinic)
    assert commits == [True]
    assert db.session.last_seen_at > datetime.now(timezone.utc) - timedelta(seconds=5)


@pytest.mark.asyncio
async def test_a_session_never_stamped_is_stamped_on_its_first_request():
    db = AuthorityDB("doctor", clinic_id=1, has_access=True)
    commits: list[bool] = []
    db.commit = lambda: commits.append(True)
    assert db.session.last_seen_at is None
    await deps.get_current_user(request=_request(), token=_token(), db=db, clinic=db.clinic)
    assert commits == [True]


@pytest.mark.asyncio
async def test_a_revoked_session_is_denied_even_when_recently_stamped():
    """The throttle skips only the write. A revoked session must still be
    rejected even though it was stamped 10s ago and the throttle window (60s)
    would otherwise skip the write path entirely."""
    db = AuthorityDB("doctor", clinic_id=1, has_access=True)
    db.session.revoked_at = datetime.now(timezone.utc)
    db.session.last_seen_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    with pytest.raises(HTTPException) as exc_info:
        await deps.get_current_user(request=_request(), token=_token(), db=db, clinic=db.clinic)
    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_a_forced_password_change_is_enforced_even_when_recently_stamped():
    """Same guarantee for the password-change gate: a fresh stamp must not
    short-circuit `enforce_password_change`."""
    db = AuthorityDB("doctor", clinic_id=1, has_access=True)
    db.user.must_change_password = True
    db.session.last_seen_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    with pytest.raises(HTTPException) as exc_info:
        await deps.get_current_user(request=_request(), token=_token(), db=db, clinic=db.clinic)
    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_the_rls_identity_set_by_authentication_reaches_the_route():
    """Why the dependency stays async: a ContextVar set inside a threadpool call
    is discarded when the call returns, and the route reads these."""
    db = AuthorityDB("doctor", clinic_id=1, has_access=True)
    try:
        await deps.get_current_user(request=_request(), token=_token(), db=db, clinic=db.clinic)
        assert rls_session.get_current_clinic() == 1
        assert rls_session.get_current_user() == 4
    finally:
        rls_session.set_current_clinic(None)
        rls_session.set_current_user(None)
