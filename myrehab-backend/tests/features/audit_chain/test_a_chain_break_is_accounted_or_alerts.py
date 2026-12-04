"""NEW-2: every break in an audit hash chain is accounted for by a signed operator record, or it fails.

Staging 2026-10-11 (staging-probes/NEW-2/before.txt): audit_logs breaks at ids 1787 and 1792
(rows deleted 2026-10-02); the verify job has failed every run since F-08 and operator alert 825
is open, and nothing could record the cause: a hand-resolved alert left no trace and was raised
again by the next run. Invariant: an operator's acknowledgement is a signed, chained audit_logs
row naming the exact ids and the cause; it turns exactly those ids into accounted breaks and
resolves the chain's alerts. A forged or unsigned acknowledgement accounts for nothing, and any
break it does not name (a later deletion) keeps failing.

Requires Postgres (advisory lock + UNIQUE semantics), like the rest of the audit-chain suite.
"""
import json
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="audit chain tests require Postgres (advisory lock + UNIQUE semantics)",
    ),
]

from app.core.config import settings
from app.db.database import SessionLocal
from app.models.audit_log import AuditLog
from app.models.notification import Notification
from app.models.user import User
from app.services import audit_chain as ac

REASON = "Rows removed by a maintenance script run as the owner role; incident INC-1 closed."


def _security(actor_id):
    return AuditLog(event_type="auth.login", actor_id=actor_id, actor_role="doctor", resource_type="auth",
                    resource_id=str(actor_id), action="login", ip_address="10.0.0.1", success="true")


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(ac, "chain_is_enabled", lambda db, clinic_id=None: True)
    monkeypatch.setattr(settings, "MYREHAB_SIGNING_KEY_V1", "synthetic-ack-signing-key")
    s = SessionLocal()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


def _broken_chain(db, rows=5, delete_offset=1):
    for i in range(rows):
        db.add(_security(i + 1))
    db.commit()
    ac.chain_pending_rows(db, spec=ac.SECURITY_CHAIN)
    victim = db.query(AuditLog).order_by(AuditLog.id.asc()).offset(delete_offset).first()
    db.query(AuditLog).filter(AuditLog.id == victim.id).delete()
    db.commit()
    report = ac.verify_chain(db, spec=ac.SECURITY_CHAIN)
    assert report["ok"] is False and report["unaccounted_broken_link"], report
    return report


def _ack_row(payload, signature):
    return AuditLog(event_type=ac.BREAK_ACKNOWLEDGED_EVENT, actor_id=9, actor_role="admin",
                    resource_type="audit_chain", resource_id="audit_logs", action="acknowledge_break",
                    detail=json.dumps({"payload": payload, "signature": signature}), success="true")


def test_an_acknowledged_break_is_accounted_and_its_alert_resolved(db):
    operator = User(hashed_password="x", role="admin", is_active=True)
    db.add(operator)
    db.commit()
    db.add(Notification(user_id=operator.id, title="Audit chain integrity failure: audit_logs", body="b",
                        notification_type="operator_alert", priority="critical", category="operations",
                        dedup_key="audit_chain:audit_logs:t=[]:b=[2]", delivery_channel="in_app"))
    db.commit()
    broken = _broken_chain(db)["unaccounted_broken_link"]

    out = ac.acknowledge_chain_break(db, spec=ac.SECURITY_CHAIN, actor_id=operator.id, actor_role="admin",
                                     reason=REASON)
    assert out["acknowledged"]["broken_link"] == broken and out["alerts_resolved"] == 1
    report = ac.verify_chain(db, spec=ac.SECURITY_CHAIN)
    assert report["ok"] is True
    assert report["broken_link"] == broken, "the break itself is still reported, never hidden"
    assert report["accounted_broken_link"] == broken and report["unaccounted_broken_link"] == []
    assert db.query(Notification).filter(Notification.is_resolved.is_(False)).count() == 0
    record = db.query(AuditLog).filter(AuditLog.event_type == ac.BREAK_ACKNOWLEDGED_EVENT).one()
    assert REASON in json.loads(record.detail)["payload"] and record.actor_id == operator.id
    # The acknowledgement is itself chained, so altering it later is tampering.
    ac.chain_pending_rows(db, spec=ac.SECURITY_CHAIN)
    db.expire_all()
    assert db.get(AuditLog, record.id).record_hash is not None
    assert ac.verify_chain(db, spec=ac.SECURITY_CHAIN)["ok"] is True


def test_a_break_the_acknowledgement_does_not_name_still_fails(db):
    _broken_chain(db)
    ac.acknowledge_chain_break(db, spec=ac.SECURITY_CHAIN, actor_id=1, actor_role="admin", reason=REASON)
    ac.chain_pending_rows(db, spec=ac.SECURITY_CHAIN)
    later = db.query(AuditLog).order_by(AuditLog.id.desc()).offset(1).first()  # a later, unrelated deletion
    db.query(AuditLog).filter(AuditLog.id == later.id).delete()
    db.commit()
    report = ac.verify_chain(db, spec=ac.SECURITY_CHAIN)
    assert report["ok"] is False
    assert report["unaccounted_broken_link"]
    assert set(report["unaccounted_broken_link"]).isdisjoint(report["accounted_broken_link"])


def test_a_forged_or_unsigned_acknowledgement_accounts_for_nothing(db):
    broken = _broken_chain(db)["unaccounted_broken_link"]
    payload = json.dumps({"table": "audit_logs", "broken_link": broken, "tampered": [], "reason": REASON},
                         sort_keys=True, separators=(",", ":"))
    db.add(_ack_row(payload, "0" * 64))
    db.add(_ack_row(payload, None))
    db.commit()
    report = ac.verify_chain(db, spec=ac.SECURITY_CHAIN)
    assert report["ok"] is False and report["unaccounted_broken_link"] == broken


def test_an_acknowledgement_for_one_chain_never_accounts_for_the_other(db):
    broken = _broken_chain(db)["unaccounted_broken_link"]
    payload = json.dumps({"table": "ai_audit_logs", "broken_link": broken, "tampered": [], "reason": REASON},
                         sort_keys=True, separators=(",", ":"))
    db.add(_ack_row(payload, ac._ack_signature(payload)))
    db.commit()
    assert ac.verify_chain(db, spec=ac.SECURITY_CHAIN)["unaccounted_broken_link"] == broken


def test_an_acknowledgement_is_refused_without_a_cause_a_break_or_a_signing_key(db, monkeypatch):
    with pytest.raises(ValueError, match="no unaccounted break"):
        ac.acknowledge_chain_break(db, spec=ac.SECURITY_CHAIN, actor_id=1, actor_role="admin", reason=REASON)
    _broken_chain(db)
    with pytest.raises(ValueError, match="cause"):
        ac.acknowledge_chain_break(db, spec=ac.SECURITY_CHAIN, actor_id=1, actor_role="admin", reason="deleted")
    monkeypatch.setattr(settings, "MYREHAB_SIGNING_KEY_V1", "")
    with pytest.raises(RuntimeError, match="signing key"):
        ac.acknowledge_chain_break(db, spec=ac.SECURITY_CHAIN, actor_id=1, actor_role="admin", reason=REASON)
    assert db.query(AuditLog).filter(AuditLog.event_type == ac.BREAK_ACKNOWLEDGED_EVENT).count() == 0
