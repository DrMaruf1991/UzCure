"""N-1: the daily evidence-ledger verification runs against the real ledger and fails loudly.

Staging, 2026-10-09 04:00Z: `ERROR [CRON] Chain verification failed: type object 'EvidenceLedger' has no
attribute 'id'`, and the run ledger recorded "executed". The verifier ordered by EvidenceLedger.id (the
primary key is plan_id) and walked a prev_ledger_id link no writer has ever written; the job's
`except Exception` swallowed the AttributeError. These tests run the real job over a seeded ledger.
"""
from __future__ import annotations

import ast
import hashlib
import hmac
import inspect
import textwrap
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.services import background_scheduler as bs
from app.services.rehab import evidence_ledger_integrity as integrity
from tests.support import create_sqlite_schema

KEY_V1 = "k1-" + "x" * 40
KEY_V2 = "k2-" + "y" * 40


def _signature(key: str, plan_hash: str) -> str:
    return hmac.new(key.encode(), plan_hash.encode(), hashlib.sha256).hexdigest()


@pytest.fixture
def ledger(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_sqlite_schema(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(bs, "SessionLocal", factory)
    monkeypatch.setattr(integrity, "configured_signing_keys", lambda: {1: KEY_V1, 2: KEY_V2})
    alerts = []
    monkeypatch.setattr(bs, "_alert_evidence_ledger", lambda key, title, body: alerts.append((key, title, body)))

    def add(*, version=1, key=None, plan_hash=None, signature=None, erased=False):
        plan_hash = plan_hash or hashlib.sha256(uuid.uuid4().bytes).hexdigest()
        plan_id = uuid.uuid4()
        values = {
            "plan_id": plan_id.hex, "patient_id": 1, "clinic_id": 1,
            # The portable (SQLite) schema stores the PostgreSQL ARRAY columns as JSON text.
            "packs": "[]" if erased else '["pack"]', "rules": "[]",
            "drugs": "{}" if erased else '{"drug_interactions": []}',
            "plan_hash": plan_hash,
            "sig": signature or _signature(key or (KEY_V1 if version == 1 else KEY_V2), plan_hash),
            "version": version,
        }
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO evidence_ledger (plan_id, patient_id, clinic_id, guideline_pack_ids, "
                "safety_rules_fired, drug_verification, is_fully_compliant, plan_hash, ledger_signature, "
                "signing_key_version) VALUES (:plan_id, :patient_id, :clinic_id, :packs, :rules, :drugs, 0, "
                ":plan_hash, :sig, :version)"), values)
        return str(plan_id)

    yield add, alerts
    engine.dispose()


def _run_job():
    return bs.chain_verification_job.__wrapped__()


def test_a_sound_ledger_verifies_every_row(ledger):
    add, alerts = ledger
    for _ in range(3):
        add()
    add(version=2)
    add(erased=True)  # an erased row keeps plan_hash and signature, so it still verifies
    assert _run_job() == 5
    assert alerts == []


def test_every_row_is_read_in_batches():
    from types import SimpleNamespace

    rows = [(uuid.UUID(int=i), "h%d" % i, _signature(KEY_V1, "h%d" % i), 1) for i in range(1, 6)]

    class Query:
        def __init__(self):
            self.after = None

        def order_by(self, *_):
            return self

        def filter(self, clause):
            self.after = clause.right.value
            return self

        def limit(self, n):
            return SimpleNamespace(all=lambda: [r for r in rows if self.after is None or r[0] > self.after][:n])

    db = SimpleNamespace(query=lambda *a: Query())
    seen = []
    report = integrity.verify_ledger_signatures(db, keys={1: KEY_V1}, batch=2, on_batch=seen.append)
    assert (report.checked, report.ok, seen) == (5, True, [2, 4, 5])


def test_a_tampered_row_fails_the_run_and_alerts(ledger):
    add, alerts = ledger
    add()
    bad = add(signature="0" * 64)
    with pytest.raises(RuntimeError, match="evidence ledger integrity failure"):
        _run_job()
    assert len(alerts) == 1 and bad in alerts[0][0] and "integrity failure" in alerts[0][1]


def test_a_row_signed_with_an_unconfigured_key_fails(ledger):
    add, alerts = ledger
    odd = add(version=7, key=KEY_V1)
    with pytest.raises(RuntimeError):
        _run_job()
    assert odd in alerts[0][0]


def test_a_verification_that_cannot_run_is_not_swallowed(ledger, monkeypatch):
    """The staging failure, reproduced: a model AttributeError fails the run and alerts."""
    _, alerts = ledger

    def broken(db, **_):
        raise AttributeError("type object 'EvidenceLedger' has no attribute 'id'")

    monkeypatch.setattr(integrity, "verify_ledger_signatures", broken)
    with pytest.raises(AttributeError, match="has no attribute 'id'"):
        _run_job()
    assert alerts and alerts[0][1] == "Evidence ledger verification did not run"


def test_the_failed_run_is_recorded_as_an_error(monkeypatch):
    from apscheduler.events import EVENT_JOB_ERROR, JobExecutionEvent

    recorded = []
    monkeypatch.setattr(bs, "_record_job_run_off_the_loop", lambda *a: recorded.append(a))
    bs._on_job_event(JobExecutionEvent(EVENT_JOB_ERROR, "chain_verification", "default", None,
                                       exception=RuntimeError("evidence ledger integrity failure")))
    assert recorded[0][0] == "error"


def _verification_jobs():
    return [obj for name, obj in vars(bs).items()
            if name.endswith("_job") and "verif" in name and callable(obj)]


def test_no_verification_job_swallows_an_exception():
    """Guard: every except clause in a *verif*_job re-raises, so a verifier's AttributeError (or any
    error) reaches the run ledger as a failed run instead of a log line under "executed"."""
    jobs = _verification_jobs()
    assert {j.__name__ for j in jobs} >= {"chain_verification_job", "ai_audit_chain_verify_job"}
    offenders = []
    for job in jobs:
        tree = ast.parse(textwrap.dedent(inspect.getsource(inspect.unwrap(job))))
        for handler in ast.walk(tree):
            if isinstance(handler, ast.ExceptHandler):
                last = handler.body[-1]
                if not isinstance(last, ast.Raise):
                    offenders.append(f"{job.__name__}:{handler.lineno}")
    assert offenders == [], offenders


def test_the_guard_sees_a_swallowing_handler():
    sample = "def x_verify_job():\n    try:\n        f()\n    except Exception as e:\n        log(e)\n"
    handlers = [h for h in ast.walk(ast.parse(sample)) if isinstance(h, ast.ExceptHandler)]
    assert handlers and not isinstance(handlers[0].body[-1], ast.Raise)


def test_the_dead_verifier_is_gone():
    import importlib.util

    assert importlib.util.find_spec("app.services.rehab.evidence_provenance_chain") is None
