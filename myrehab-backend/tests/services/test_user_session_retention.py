"""`user_sessions` must shed finished rows and keep live ones.

Measured on production: 28,328 rows, 24,581 of them already past expires_at and
only 647 live. Every sign-in and every workspace entry mints a row, and nothing
ever removed one, so the table grew monotonically and /auth/sessions scanned it.
The scheduler ledger and plan-generation jobs both already had retention; this
table was simply never given any.

The risk in adding one is deleting the wrong rows, so both directions are
asserted here: a live session survives regardless of age, a recently-revoked one
survives long enough to still answer "who was signed in when", and only rows
finished more than the retention window ago are removed.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.db.database import Base, SessionLocal, engine
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from app.models.user import User
from app.models.user_session import UserSession
from app.services.background_scheduler import user_session_retention_job


@pytest.fixture(autouse=True)
def _schema():
    create_all_sqlite_safe(engine, Base)


@pytest.fixture
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _now():
    return datetime.now(timezone.utc)


@pytest.fixture
def seeded(db_session):
    """One row for each case the retention rule has to distinguish."""
    user = User(role="doctor", is_active=True)
    db_session.add(user)
    db_session.commit()

    rows = {
        # live and current — must never be touched
        "live": UserSession(user_id=user.id, is_active=True, revoked_at=None,
                            expires_at=_now() + timedelta(days=30)),
        # live but minted long ago — age alone is not a reason to delete
        "old_but_live": UserSession(user_id=user.id, is_active=True, revoked_at=None,
                                    expires_at=_now() + timedelta(days=1)),
        # revoked yesterday — still needed to answer "who was signed in when"
        "recently_revoked": UserSession(user_id=user.id, is_active=False,
                                        revoked_at=_now() - timedelta(days=1),
                                        expires_at=_now() + timedelta(days=29)),
        # finished long ago — the rows the table is drowning in
        "long_revoked": UserSession(user_id=user.id, is_active=False,
                                    revoked_at=_now() - timedelta(days=60),
                                    expires_at=_now() - timedelta(days=30)),
        "long_expired": UserSession(user_id=user.id, is_active=False, revoked_at=None,
                                    expires_at=_now() - timedelta(days=90)),
    }
    for row in rows.values():
        db_session.add(row)
    db_session.commit()
    for row in rows.values():
        db_session.refresh(row)
    return {name: row.id for name, row in rows.items()}


@pytest.mark.asyncio
async def test_finished_sessions_are_pruned(seeded, db_session):
    await user_session_retention_job()
    remaining = {row.id for row in db_session.query(UserSession).all()}
    assert seeded["long_revoked"] not in remaining, "A session revoked 60 days ago was kept."
    assert seeded["long_expired"] not in remaining, "A session expired 90 days ago was kept."


@pytest.mark.asyncio
async def test_live_sessions_survive_whatever_their_age(seeded, db_session):
    """The direction that matters: retention must never sign anyone out."""
    await user_session_retention_job()
    remaining = {row.id for row in db_session.query(UserSession).all()}
    assert seeded["live"] in remaining, "A live session was deleted by retention."
    assert seeded["old_but_live"] in remaining, "A live session was deleted for being old."


@pytest.mark.asyncio
async def test_a_recent_revocation_is_still_auditable(seeded, db_session):
    """Revoking is the moment you most want the record kept."""
    await user_session_retention_job()
    remaining = {row.id for row in db_session.query(UserSession).all()}
    assert seeded["recently_revoked"] in remaining, (
        "A session revoked yesterday was deleted, so the reason it was revoked "
        "is no longer answerable."
    )


@pytest.mark.asyncio
async def test_running_twice_changes_nothing_further(seeded, db_session):
    """Idempotent: a daily job must not behave differently on the second run."""
    await user_session_retention_job()
    after_first = {row.id for row in db_session.query(UserSession).all()}
    await user_session_retention_job()
    after_second = {row.id for row in db_session.query(UserSession).all()}
    assert after_first == after_second
