"""Integration tests for the tamper-evident AI audit hash chain.

Covers the single-writer worker, the verifier, and the external anchor:
  * worker chains pending rows in id order (incl. backfill of pre-existing rows)
  * verifier passes on a clean chain; pending (unchained) rows are benign
  * tamper (row content altered) is detected
  * deletion (broken linkage) is detected
  * idempotent re-runs chain nothing
  * the cross-container single-writer advisory lock makes a 2nd chainer skip
  * external anchor: export, verify, and detect post-anchor tamper / forged sig

Requires Postgres (advisory lock + real UNIQUE semantics); skips on SQLite,
mirroring the existing plan_generation integration suite.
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

from app.db.database import SessionLocal
from app.models.ai_audit_log import AIAuditLog
from app.services import audit_chain as ac


def _mk(audit_id, action="plan_generation", patient=10):
    return AIAuditLog(
        audit_id=audit_id,
        action_type=action,
        patient_id=patient,
        user_id=1,
        status="completed",
        input_summary=f"{action} {patient}",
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


def test_worker_chains_and_verifies(db, chain_on):
    for i in range(4):
        db.add(_mk(f"c{i}", patient=10 + i))
    db.commit()
    # All rows start unchained.
    assert db.query(AIAuditLog).filter(AIAuditLog.record_hash.is_(None)).count() == 4

    rep = ac.chain_pending_rows(db)
    assert rep["chained"] == 4

    v = ac.verify_chain(db)
    assert v["ok"] is True
    assert v["chained"] == 4
    assert v["pending"] == 0
    # First chained row links to genesis.
    first = db.query(AIAuditLog).order_by(AIAuditLog.id.asc()).first()
    assert first.prev_hash == ac.GENESIS_HASH


def test_pending_rows_are_benign(db, chain_on):
    db.add(_mk("p0"))
    db.commit()
    ac.chain_pending_rows(db)
    # A new row arrives, not yet chained.
    db.add(_mk("p1", action="plan_approval", patient=20))
    db.commit()
    v = ac.verify_chain(db)
    assert v["ok"] is True          # pending is NOT a failure
    assert v["pending"] == 1
    # Worker keeps up.
    assert ac.chain_pending_rows(db)["chained"] == 1
    assert ac.verify_chain(db)["pending"] == 0


def test_idempotent_rerun(db, chain_on):
    db.add(_mk("i0"))
    db.commit()
    assert ac.chain_pending_rows(db)["chained"] == 1
    assert ac.chain_pending_rows(db)["chained"] == 0   # nothing left to chain


def test_tamper_is_detected(db, chain_on):
    for i in range(3):
        db.add(_mk(f"t{i}", patient=30 + i))
    db.commit()
    ac.chain_pending_rows(db)
    mid = db.query(AIAuditLog).order_by(AIAuditLog.id.asc()).all()[1].id

    db.query(AIAuditLog).filter(AIAuditLog.id == mid).update({"patient_id": 999})
    db.commit()

    v = ac.verify_chain(db)
    assert v["ok"] is False
    assert mid in v["tampered"]


def test_deletion_is_detected(db, chain_on):
    for i in range(4):
        db.add(_mk(f"d{i}", patient=40 + i))
    db.commit()
    ac.chain_pending_rows(db)
    rows = db.query(AIAuditLog).order_by(AIAuditLog.id.asc()).all()
    victim = rows[1].id

    db.query(AIAuditLog).filter(AIAuditLog.id == victim).delete()
    db.commit()

    v = ac.verify_chain(db)
    assert v["ok"] is False
    assert len(v["broken_link"]) >= 1


def test_single_writer_lock_skips_second_chainer(db, chain_on):
    db.add(_mk("L0"))
    db.commit()
    ac.chain_pending_rows(db)

    # Hold the global chainer lock on a separate session.
    from app.services.distributed_lock import DistributedLock

    holder_session = SessionLocal()
    holder = DistributedLock(
        holder_session, ac._CHAINER_LOCK_NAMESPACE, ac._CHAINER_LOCK_KEY, timeout=0
    )
    try:
        assert holder.try_lock() is True
        db.add(_mk("L1", action="plan_approval", patient=50))
        db.commit()
        # While the lock is held elsewhere, the worker must skip (no chaining).
        rep = ac.chain_pending_rows(db)
        assert rep.get("skipped") == "another_chainer_active"
        assert rep["chained"] == 0
    finally:
        holder.release()
        holder_session.close()

    # Lock free again -> the pending row gets chained.
    assert ac.chain_pending_rows(db)["chained"] == 1
    assert ac.verify_chain(db)["ok"] is True


def test_external_anchor_roundtrip_and_tamper(db, chain_on):
    for i in range(3):
        db.add(_mk(f"a{i}", patient=60 + i))
    db.commit()
    ac.chain_pending_rows(db)

    anchor = ac.export_anchor(db)
    assert ac.verify_against_anchor(db, anchor)["ok"] is True

    # Tamper the anchored tip after issuing the anchor -> verify must fail.
    tip = db.query(AIAuditLog).order_by(AIAuditLog.id.desc()).first()
    db.query(AIAuditLog).filter(AIAuditLog.id == tip.id).update({"patient_id": 555})
    db.commit()
    assert ac.verify_against_anchor(db, anchor)["ok"] is False


def test_external_anchor_signature_tamper(db, chain_on):
    db.add(_mk("s0"))
    db.commit()
    ac.chain_pending_rows(db)
    anchor = ac.export_anchor(db)
    if not anchor.get("signed"):
        pytest.skip("signing key unavailable in this environment")
    forged = dict(anchor)
    forged["anchor"] = anchor["anchor"].replace('"tip_id"', '"tip_id_x"')
    res = ac.verify_against_anchor(db, forged)
    assert res["ok"] is False
