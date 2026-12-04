"""The audit hash chain must be switched on by the boot seed, and never verified by silence.

`seed_default_flags` had no caller: the feature_flags table was empty on
staging, so `audit_hash_chain` resolved to disabled, the chainer and the verify
job returned without doing anything, and the scheduler run ledger recorded
both as "executed". Two fixes, both pinned here: the boot seed orchestrator
calls the flag seed (idempotent, inserts only what is absent), and the verify
job reports an ERROR and fails its run when the chain is off.
"""

from __future__ import annotations

import asyncio
import logging

import pytest

from app.seeds import run_all
from app.services import audit_chain, background_scheduler, feature_flags


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class _Session:
    def close(self):
        pass


def test_the_boot_seed_orchestrator_seeds_the_default_flags(monkeypatch):
    seeded: list = []
    for name in (
        "run_exercise_seeder",
        "run_v61_seeds",
        "run_db_seeder_extras",
        "run_test_user_seed",
    ):
        monkeypatch.setattr(run_all, name, lambda: None)
    import app.db.database as database

    monkeypatch.setattr(database, "SessionLocal", _Session)
    monkeypatch.setattr(feature_flags, "seed_default_flags", lambda db: seeded.append(db))

    assert run_all._run_all_seeds() is False
    assert len(seeded) == 1, "seed_default_flags must run once per boot seed"


def test_a_flag_seed_failure_fails_the_boot_seed(monkeypatch):
    for name in (
        "run_exercise_seeder",
        "run_v61_seeds",
        "run_db_seeder_extras",
        "run_test_user_seed",
    ):
        monkeypatch.setattr(run_all, name, lambda: None)

    def _boom():
        raise RuntimeError("feature_flags table missing")

    monkeypatch.setattr(run_all, "run_feature_flag_seed", _boom)
    assert run_all._run_all_seeds() is True


def test_the_flag_seed_inserts_only_the_missing_rows():
    """Idempotent: an operator's explicit row is never rewritten by the boot seed."""
    from unittest.mock import MagicMock

    db = MagicMock()
    existing = {"audit_hash_chain"}

    def _first_for(name):
        return MagicMock() if name in existing else None

    class _Query:
        def __init__(self, name=None):
            self.name = name

        def filter(self, clause):
            return _Query(clause.right.value)

        def first(self):
            return _first_for(self.name)

        def all(self):
            return []

    db.query.side_effect = lambda *a, **k: _Query()
    feature_flags.seed_default_flags(db)
    assert db.add.call_count == len(feature_flags.DEFAULT_FLAGS) - 1
    added = {call.args[0].name for call in db.add.call_args_list}
    assert "audit_hash_chain" not in added


def test_the_verify_job_reports_an_error_when_the_chain_is_off(monkeypatch, caplog):
    monkeypatch.setattr(background_scheduler, "SessionLocal", _Session)
    monkeypatch.setattr(audit_chain, "chain_is_enabled", lambda db, clinic_id=None: False)
    verified: list = []
    monkeypatch.setattr(
        audit_chain, "verify_chain", lambda db, limit, spec: verified.append(spec) or {}
    )
    with caplog.at_level(logging.ERROR, logger="app.services.background_scheduler"):
        with pytest.raises(RuntimeError, match="audit_hash_chain flag is OFF"):
            _run(background_scheduler.ai_audit_chain_verify_job())
    assert not verified
    assert any(
        "AUDIT CHAIN NOT VERIFIED" in record.getMessage() and record.levelno == logging.ERROR
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]


def test_the_verify_job_still_reports_a_verified_chain(monkeypatch, caplog):
    monkeypatch.setattr(background_scheduler, "SessionLocal", _Session)
    monkeypatch.setattr(audit_chain, "chain_is_enabled", lambda db, clinic_id=None: True)
    monkeypatch.setattr(
        audit_chain,
        "verify_chain",
        lambda db, limit, spec: {"table": spec.label, "ok": True, "chained": 3, "pending": 0},
    )
    with caplog.at_level(logging.INFO, logger="app.services.background_scheduler"):
        assert _run(background_scheduler.ai_audit_chain_verify_job()) is None
    assert any("verify OK" in record.getMessage() for record in caplog.records)
    assert not any(record.levelno == logging.ERROR for record in caplog.records)
