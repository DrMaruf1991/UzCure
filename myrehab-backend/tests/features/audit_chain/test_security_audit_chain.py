"""Integration tests for the tamper-evident SECURITY audit hash chain.

The v1022 extension chains the generic ``audit_logs`` table (privileged admin
mutations + auth events + PHI-read access events) with the same single-writer /
UNIQUE-prev_hash design as the clinical AI ledger. Covers:
  * the security chain links pending audit_logs rows and verifies clean
  * tamper (row content altered via raw SQL) is detected
  * deletion (broken linkage) is detected
  * the two chains are independent (chaining one advances only that one)
  * anchors are table-scoped (an AI anchor cannot vouch for the security chain)

Requires Postgres (advisory lock + real UNIQUE semantics); skips on SQLite,
mirroring the existing audit-chain suite.
"""
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="audit chain tests require Postgres (advisory lock + UNIQUE semantics)",
    ),
]

from sqlalchemy import text

from app.db.database import SessionLocal
from app.models.ai_audit_log import AIAuditLog
from app.models.audit_log import AuditLog
from app.services import audit_chain as ac


def _mk_security(event="auth.login", actor_id=1, success="true", detail=None):
    return AuditLog(
        event_type=event,
        actor_id=actor_id,
        actor_role="doctor",
        resource_type="auth",
        resource_id=str(actor_id),
        action=event.split(".", 1)[1],
        detail=detail,
        ip_address="10.0.0.1",
        success=success,
    )


def _mk_ai(audit_id, patient=10):
    return AIAuditLog(
        audit_id=audit_id,
        action_type="plan_generation",
        patient_id=patient,
        user_id=1,
        status="completed",
    )


@pytest.fixture
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


@pytest.fixture
def chain_on(monkeypatch):
    """Force the feature flag ON for the test (production defaults OFF)."""
    monkeypatch.setattr(ac, "chain_is_enabled", lambda db, clinic_id=None: True)


def test_security_chain_links_and_verifies(db, chain_on):
    for i in range(4):
        db.add(_mk_security(actor_id=i + 1, detail=f"event {i}"))
    db.commit()
    assert db.query(AuditLog).filter(AuditLog.record_hash.is_(None)).count() == 4

    rep = ac.chain_pending_rows(db, spec=ac.SECURITY_CHAIN)
    assert rep["chained"] == 4

    v = ac.verify_chain(db, spec=ac.SECURITY_CHAIN)
    assert v["ok"] is True
    assert v["table"] == "audit_logs"
    assert v["chained"] == 4
    assert v["pending"] == 0
    first = db.query(AuditLog).order_by(AuditLog.id.asc()).first()
    assert first.prev_hash == ac.GENESIS_HASH


def test_security_chain_tamper_is_detected(db, chain_on):
    for i in range(3):
        db.add(_mk_security(actor_id=i + 1))
    db.commit()
    ac.chain_pending_rows(db, spec=ac.SECURITY_CHAIN)

    victim = db.query(AuditLog).order_by(AuditLog.id.asc()).offset(1).first()
    # Raw SQL, as an attacker with DB access would: flip a failed login to ok.
    db.execute(
        text("UPDATE audit_logs SET success = 'false' WHERE id = :id"), {"id": victim.id}
    )
    db.commit()

    v = ac.verify_chain(db, spec=ac.SECURITY_CHAIN)
    assert v["ok"] is False
    assert victim.id in v["tampered"]


def test_security_chain_deletion_is_detected(db, chain_on):
    for i in range(3):
        db.add(_mk_security(actor_id=i + 1))
    db.commit()
    ac.chain_pending_rows(db, spec=ac.SECURITY_CHAIN)

    victim = db.query(AuditLog).order_by(AuditLog.id.asc()).offset(1).first()
    db.query(AuditLog).filter(AuditLog.id == victim.id).delete()
    db.commit()

    v = ac.verify_chain(db, spec=ac.SECURITY_CHAIN)
    assert v["ok"] is False
    assert len(v["broken_link"]) >= 1


def test_chains_are_independent(db, chain_on):
    db.add(_mk_ai("ind-0"))
    db.add(_mk_security())
    db.commit()

    # Chain ONLY the AI ledger: the security row must stay pending.
    ac.chain_pending_rows(db, spec=ac.AI_CHAIN)
    assert db.query(AuditLog).filter(AuditLog.record_hash.is_(None)).count() == 1
    assert db.query(AIAuditLog).filter(AIAuditLog.record_hash.is_(None)).count() == 0

    v_sec = ac.verify_chain(db, spec=ac.SECURITY_CHAIN)
    assert v_sec["chained"] == 0 and v_sec["pending"] == 1

    ac.chain_pending_rows(db, spec=ac.SECURITY_CHAIN)
    assert ac.verify_chain(db, spec=ac.SECURITY_CHAIN)["ok"] is True
    assert ac.verify_chain(db, spec=ac.AI_CHAIN)["ok"] is True


def test_anchor_is_table_scoped(db, chain_on):
    db.add(_mk_ai("anc-0"))
    db.add(_mk_security())
    db.commit()
    ac.chain_pending_rows(db, spec=ac.AI_CHAIN)
    ac.chain_pending_rows(db, spec=ac.SECURITY_CHAIN)

    sec_anchor = ac.export_anchor(db, spec=ac.SECURITY_CHAIN)
    assert '"table":"audit_logs"' in sec_anchor["anchor"]
    # Resolves its chain from the payload...
    assert ac.verify_against_anchor(db, sec_anchor)["ok"] is True
    # ...and refuses to vouch for a different chain when one is pinned.
    out = ac.verify_against_anchor(db, sec_anchor, spec=ac.AI_CHAIN)
    assert out["ok"] is False
    assert "not" in out["detail"]


@pytest.mark.parametrize("spec", [ac.AI_CHAIN, ac.SECURITY_CHAIN], ids=["clinical", "security"])
@pytest.mark.parametrize("verification", ["chain", "anchor"])
def test_verifiers_detect_committed_prefix_changes_with_cached_rows(db, chain_on, spec, verification):
    for index in range(3):
        db.add(_mk_ai(f"cached-{index}") if spec is ac.AI_CHAIN else _mk_security(actor_id=index + 1))
    db.commit()
    ac.chain_pending_rows(db, spec=spec)
    anchor = ac.export_anchor(db, spec=spec)
    # Hold ORM identities across the out-of-band SQL commit, as the production
    # SessionLocal does (expire_on_commit=False). The anchored tip is untouched.
    cached = db.query(spec.model).order_by(spec.model.id).all()
    victim_id = cached[1].id
    if spec is ac.AI_CHAIN:
        db.execute(text("UPDATE ai_audit_logs SET output_summary='altered plan' WHERE id=:id"), {"id": victim_id})
        assert cached[1].output_summary is None
    else:
        db.execute(text("UPDATE audit_logs SET success='false' WHERE id=:id"), {"id": victim_id})
        assert cached[1].success == "true"
    db.commit()
    report = (ac.verify_chain(db, spec=spec) if verification == "chain"
              else ac.verify_against_anchor(db, anchor, spec=spec))
    assert report["ok"] is False
    if verification == "chain":
        assert victim_id in report["tampered"]


@pytest.mark.parametrize("spec", [ac.AI_CHAIN, ac.SECURITY_CHAIN], ids=["clinical", "security"])
def test_anchor_verification_is_limited_to_its_original_prefix(db, chain_on, spec):
    db.add(_mk_ai("anchor-original") if spec is ac.AI_CHAIN else _mk_security())
    db.commit()
    ac.chain_pending_rows(db, spec=spec)
    anchor = ac.export_anchor(db, spec=spec)
    later = _mk_ai("anchor-later") if spec is ac.AI_CHAIN else _mk_security(actor_id=2)
    db.add(later)
    db.commit()
    ac.chain_pending_rows(db, spec=spec)
    # Legitimate subsequent records do not change what the earlier anchor covers.
    assert ac.verify_against_anchor(db, anchor, spec=spec)["ok"] is True


@pytest.mark.parametrize("spec", [ac.AI_CHAIN, ac.SECURITY_CHAIN], ids=["clinical", "security"])
def test_signed_anchor_cannot_be_downgraded_by_removing_its_signature(db, chain_on, spec, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, 'MYREHAB_SIGNING_KEY_V1', 'synthetic-anchor-signing-key')
    db.add(_mk_ai('signed-original') if spec is ac.AI_CHAIN else _mk_security())
    db.commit()
    ac.chain_pending_rows(db, spec=spec)
    anchor = ac.export_anchor(db, spec=spec)
    assert anchor['signed'] is True
    assert ac.verify_against_anchor(db, anchor, spec=spec)['ok'] is True
    # Signing policy comes from trusted configuration, never this mutable flag.
    anchor.pop('signature')
    anchor['signed'] = False
    assert ac.verify_against_anchor(db, anchor, spec=spec)['ok'] is False
