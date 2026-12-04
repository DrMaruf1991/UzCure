"""The one-time reconciliation applies the 2026-10-17 settlement rule to rows written before it."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import engineering_ledger_reconcile as reconcile  # noqa: E402
from app.features.plan_generation.infrastructure import engineering_spend_budget as budget  # noqa: E402


def _ledger(tmp_path, monkeypatch):
    path = str(tmp_path / "ledger.sqlite")
    monkeypatch.setenv("ENGINEERING_SPEND_LEDGER", path)
    monkeypatch.setenv("ENGINEERING_SPEND_SCOPE", "staging-engineering")
    budget.initialize(path, "staging-engineering", cap_usd="40", opening_cost_usd="0", proof_reference="synthetic", now=1_000)
    return path


def test_stuck_reservations_are_settled_as_the_rule_would_have(tmp_path, monkeypatch):
    path = _ledger(tmp_path, monkeypatch)
    timed_out = budget.reserve("llm:job-a:181", "2.7", now=10_000)      # a timed-out author, never settled
    rejected = budget.reserve("llm:job-b:185", ".34", now=50_000)       # a 400-rejected verify, never settled
    in_flight = budget.reserve("llm:job-c:190", ".44", now=100_000)     # younger than the guardrail
    db = sqlite3.connect(path)
    changes = reconcile.plan(db, "staging-engineering", now=100_100, rejected={"llm:job-b:185"})
    assert [(c["identity"], c["to"], c["charge_after"], c["settled"]) for c in changes] == [
        ("llm:job-a:181", "unknown", 2_700_000, 10_000 + 360),
        ("llm:job-b:185", "unsent", 0, 50_000 + 360),
    ], changes
    reconcile.apply(db, "staging-engineering", changes)
    # the timed-out call counts in full until 24 h after its latest possible end, then not at all
    assert budget.status(path, "staging-engineering", now=10_360 + 86_000)["reserved_unknown_usd"] == 2.7 + .44
    assert budget.status(path, "staging-engineering", now=10_360 + 86_401)["reserved_unknown_usd"] == .44
    # the rejected one is refunded now; the in-flight one is untouched
    rows = dict(db.execute("SELECT identity, state FROM reservations").fetchall())
    assert rows == {"llm:job-a:181": "unknown", "llm:job-b:185": "unsent", "llm:job-c:190": "reserved"}
    # idempotent: nothing left to change
    assert reconcile.plan(db, "staging-engineering", now=100_100, rejected={"llm:job-b:185"}) == []
    assert timed_out and rejected and in_flight


def test_a_row_that_moved_under_the_script_aborts_the_whole_apply(tmp_path, monkeypatch):
    path = _ledger(tmp_path, monkeypatch)
    budget.reserve("llm:job-a:181", "2.7", now=10_000)
    budget.reserve("llm:job-d:182", "2.7", now=10_001)
    db = sqlite3.connect(path)
    changes = reconcile.plan(db, "staging-engineering", now=100_000, rejected=set())
    sqlite3.connect(path).execute("UPDATE reservations SET state='settled' WHERE identity='llm:job-d:182'").connection.commit()
    try:
        reconcile.apply(db, "staging-engineering", changes)
    except SystemExit as stop:
        assert "changed under us" in str(stop)
    else:
        raise AssertionError("expected the apply to refuse")
    assert dict(db.execute("SELECT identity, state FROM reservations").fetchall()) == {"llm:job-a:181": "reserved", "llm:job-d:182": "settled"}
