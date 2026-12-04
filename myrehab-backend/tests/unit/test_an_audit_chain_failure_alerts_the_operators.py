"""F-08 (Fable red-team, b90074c): an audit-chain integrity failure is an operator alert, not a log line.

Staging: audit_logs ids 1783-1786 and 1788-1791 were deleted; `ai_audit_chain_verify_job` logged
"AUDIT CHAIN INTEGRITY FAILURE broken_link=[1787, 1792]" twice a day, recorded its run as a
success, and nothing else happened. Now every active operator (role "admin") gets one unresolved
in-app alert per distinct failure (not re-sent while it stays open), and the run fails so the
scheduler run ledger records it. Real tables (SQLite), real job; only the chain report is staged.
"""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.notification import Notification
from app.models.user import User
from app.services import audit_chain, background_scheduler
from tests.fixture_schema import create_tables

BROKEN = {"table": "audit_logs", "ok": False, "tampered": [], "broken_link": [1787, 1792],
          "chained": 2029, "pending": 0}
INTACT = {"table": "ai_audit_logs", "ok": True, "tampered": [], "broken_link": [], "chained": 10, "pending": 0}


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture
def db_factory(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_tables(engine, User, Notification)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add_all([
            User(id=1, hashed_password="x", role="admin", is_active=True),
            User(id=2, hashed_password="x", role="admin", is_active=True),
            User(id=3, hashed_password="x", role="admin", is_active=False),
            User(id=4, hashed_password="x", role="doctor", is_active=True),
        ])
        db.commit()
    monkeypatch.setattr(background_scheduler, "SessionLocal", factory)
    monkeypatch.setattr(audit_chain, "chain_is_enabled", lambda db, clinic_id=None: True)
    yield factory
    engine.dispose()


def _reports(monkeypatch, *reports):
    it = iter(reports)
    monkeypatch.setattr(audit_chain, "verify_chain", lambda db, limit, spec: next(it))


def _alerts(factory):
    with factory() as db:
        return db.query(Notification).filter(Notification.notification_type == "operator_alert").all()


def test_a_broken_chain_alerts_every_active_operator_and_fails_the_run(db_factory, monkeypatch):
    _reports(monkeypatch, BROKEN, INTACT)
    with pytest.raises(RuntimeError, match=r"audit_logs tampered=\[\] broken_link=\[1787, 1792\]"):
        _run(background_scheduler.ai_audit_chain_verify_job())
    alerts = _alerts(db_factory)
    assert sorted(a.user_id for a in alerts) == [1, 2], "only active operators, each once"
    for alert in alerts:
        assert alert.priority == "critical" and not alert.is_resolved
        assert "audit_logs" in alert.title and "1787" in alert.body and "1792" in alert.body


def test_the_same_open_failure_is_not_resent_but_still_fails_every_run(db_factory, monkeypatch):
    _reports(monkeypatch, BROKEN, INTACT, BROKEN, INTACT)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="audit chain integrity failure"):
            _run(background_scheduler.ai_audit_chain_verify_job())
    assert len(_alerts(db_factory)) == 2


def test_an_intact_chain_alerts_nobody(db_factory, monkeypatch):
    _reports(monkeypatch, dict(INTACT, table="audit_logs"), INTACT)
    assert _run(background_scheduler.ai_audit_chain_verify_job()) is None
    assert _alerts(db_factory) == []


def test_an_alert_nobody_can_receive_is_a_failure_not_a_delivery(db_factory, monkeypatch):
    with db_factory() as db:
        db.query(User).filter(User.role == "admin").update({"is_active": False})
        db.commit()
    _reports(monkeypatch, BROKEN, INTACT)
    with pytest.raises(RuntimeError, match="no recipient"):
        _run(background_scheduler.ai_audit_chain_verify_job())


# NEW-2: the verifier separates breaks an operator accounted for (a signed, chained
# acknowledgement naming the exact ids) from unaccounted ones; only the latter alert and fail.
ACCOUNTED = dict(BROKEN, ok=True, accounted_broken_link=[1787, 1792], unaccounted_broken_link=[],
                 accounted_tampered=[], unaccounted_tampered=[])
PARTLY = dict(BROKEN, broken_link=[1787, 1792, 2500], ok=False, accounted_broken_link=[1787, 1792],
              unaccounted_broken_link=[2500], accounted_tampered=[], unaccounted_tampered=[])


def test_breaks_an_operator_accounted_for_neither_alert_nor_fail_the_run(db_factory, monkeypatch):
    _reports(monkeypatch, ACCOUNTED, INTACT)
    assert _run(background_scheduler.ai_audit_chain_verify_job()) is None
    assert _alerts(db_factory) == []


def test_only_the_unaccounted_break_alerts_and_fails(db_factory, monkeypatch):
    _reports(monkeypatch, PARTLY, INTACT)
    with pytest.raises(RuntimeError, match=r"audit_logs tampered=\[\] broken_link=\[2500\]"):
        _run(background_scheduler.ai_audit_chain_verify_job())
    alerts = _alerts(db_factory)
    assert alerts and all("2500" in a.body and "1787" not in a.body for a in alerts)
    assert all("acknowledge-break" in a.body for a in alerts)
