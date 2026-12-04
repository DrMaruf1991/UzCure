"""Unit tests for the security audit event writers (auth + PHI-read).

These writers route auth events (login/logout/failures) and PHI-read access
events into the hash-chained ``audit_logs`` table (see
app/services/audit_chain.py, SECURITY_CHAIN). Chain mechanics are covered by
the Postgres integration suite; here we pin the writer contract:
  * correct event_type / actor / resource / success encoding
  * unknown-user failed logins record an anonymous actor (no PHI leak)
  * best-effort: a broken session never raises into the caller
"""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.audit_log import AuditLog
from app.services.admin_audit import record_auth_event, record_phi_read
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    create_tables(engine, [AuditLog.__table__])
    s = sessionmaker(bind=engine)()
    try:
        yield s
    finally:
        s.close()


def _doctor(uid=7):
    return SimpleNamespace(id=uid, role="doctor")


def test_failed_login_known_user(db):
    record_auth_event(
        db, action="login", user=_doctor(), detail="invalid_credentials", success=False
    )
    row = db.query(AuditLog).one()
    assert row.event_type == "auth.login"
    assert row.action == "login"
    assert row.actor_id == 7
    assert row.actor_role == "doctor"
    assert row.resource_type == "auth"
    assert row.success == "false"
    assert row.detail == "invalid_credentials"


def test_failed_login_unknown_user_is_anonymous(db):
    record_auth_event(db, action="login", user=None, detail="invalid_credentials", success=False)
    row = db.query(AuditLog).one()
    assert row.actor_id is None
    assert row.actor_role is None
    assert row.resource_id is None
    assert row.success == "false"


def test_successful_login_and_logout(db):
    record_auth_event(db, action="login", user=_doctor(), detail="clinic_id=2", success=True)
    record_auth_event(db, action="logout", user=_doctor(), detail="sessions_revoked=1")
    events = [r.event_type for r in db.query(AuditLog).order_by(AuditLog.id).all()]
    assert events == ["auth.login", "auth.logout"]
    assert all(r.success == "true" for r in db.query(AuditLog).all())


def test_phi_read_records_who_and_whom(db):
    record_phi_read(db, actor=_doctor(uid=9), patient_id=123, resource="patient")
    row = db.query(AuditLog).one()
    assert row.event_type == "phi.read.patient"
    assert row.action == "read"
    assert row.actor_id == 9
    assert row.resource_type == "patient"
    assert row.resource_id == "123"
    assert row.success == "true"


def test_writer_never_raises_on_broken_session(db):
    db.close()  # simulate an unusable session
    record_auth_event(db, action="login", user=_doctor(), success=False)  # must not raise
    record_phi_read(db, actor=_doctor(), patient_id=1, resource="patient")  # must not raise
