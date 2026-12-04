"""Synthetic engineering authorization; no vendor requests or real balances."""
from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys

import pytest

from app.features.plan_generation.infrastructure import engineering_spend_budget as budget


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    path = str(tmp_path / "shared.sqlite")
    monkeypatch.setenv("ENGINEERING_SPEND_LEDGER", path)
    monkeypatch.setenv("ENGINEERING_SPEND_SCOPE", "synthetic-campaign")
    budget.initialize(path, "synthetic-campaign", cap_usd="1", opening_cost_usd="0",
                      proof_reference="synthetic test only", now=100)
    return path


def test_concurrent_last_slot_and_new_case_cannot_reset_authorization(ledger):
    def attempt(identity):
        try:
            budget.reserve(identity, ".60", now=101)
            return True
        except budget.EngineeringSpendRefused:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(attempt, ["llm:case-a", "embedding:case-b"])) == 1
    assert budget.status(ledger, "synthetic-campaign", now=101)["reserved_unknown_usd"] == .6


def test_process_restart_does_not_reset_pending_or_duplicate_identity(ledger):
    budget.reserve("llm:case-a", ".6", now=101)
    script = """from app.features.plan_generation.infrastructure import engineering_spend_budget as b
try:
 b.reserve('llm:case-b','.6',now=102)
except b.EngineeringSpendRefused:
 raise SystemExit(3)
raise SystemExit(0)
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=20)
    assert result.returncode == 3, result.stderr.decode(errors="replace")
    with pytest.raises(budget.EngineeringSpendRefused):
        budget.reserve("llm:case-a", ".1", now=102)


def test_unknown_work_is_charged_in_full_and_ages_out_24h_after_its_settlement(ledger):
    """Staging 2026-10-17: twelve timed-out or rejected calls stayed `reserved` forever ($27.6 of
    the $40 authorization) and the day's first two author calls were refused. Unknown usage is
    charged at its whole reservation (never less), and like every charge it counts for 24 hours
    from its settlement, not forever."""
    first = budget.reserve("llm:a", ".7", now=101)
    budget.settle(first, None, now=102)
    state = budget.status(ledger, "synthetic-campaign", now=103)
    assert state["reserved_unknown_usd"] == .7 and state["settled_estimate_usd"] == 0
    with pytest.raises(budget.EngineeringSpendRefused):
        budget.reserve("embedding:b", ".4", now=86_000)        # 0.7 still counted within 24 h of 102
    later = budget.reserve("embedding:c", ".4", now=102 + 86_401)  # aged out: 0.4 <= cap 1
    assert later is not None
    budget.settle(later, never_sent=True, now=102 + 86_402)
    assert budget.status(ledger, "synthetic-campaign", now=102 + 86_403)["reserved_unknown_usd"] == 0
    # settling the same unknown call twice is idempotent; a later reported amount conflicts
    budget.settle(first, None, now=200_000)
    with pytest.raises(budget.EngineeringSpendRefused):
        budget.settle(first, ".5", now=200_001)


def test_a_call_still_in_flight_never_ages_out(ledger):
    """A reservation nothing finalised (a crashed process) stays counted: nothing proves it ended."""
    budget.reserve("llm:a", ".7", now=101)
    with pytest.raises(budget.EngineeringSpendRefused):
        budget.reserve("llm:b", ".4", now=1_000_000)


def test_proven_unsent_refunds_but_unknown_does_not(ledger):
    first = budget.reserve("llm:a", "1", now=101)
    budget.settle(first, never_sent=True, now=102)
    assert budget.reserve("embedding:b", "1", now=103)


def test_over_estimate_report_is_visible_and_blocks_later_work(ledger):
    first = budget.reserve("llm:a", ".5", now=101)
    budget.settle(first, "1.2", now=102)
    assert budget.status(ledger, "synthetic-campaign", now=103)["settled_estimate_usd"] == 1.2
    with pytest.raises(budget.EngineeringSpendRefused):
        budget.reserve("embedding:b", ".01", now=103)


@pytest.mark.parametrize("value", [None, "NaN", "Infinity", "-1", "wrong"])
def test_unknown_or_invalid_prices_fail_closed(ledger, value):
    with pytest.raises(budget.EngineeringSpendRefused):
        budget.reserve("llm:a", value, now=101)


def test_unknown_opening_never_turns_into_zero_after_waiting(tmp_path, monkeypatch):
    path = str(tmp_path / "unknown.sqlite")
    monkeypatch.setenv("ENGINEERING_SPEND_LEDGER", path)
    monkeypatch.setenv("ENGINEERING_SPEND_SCOPE", "unknown")
    budget.initialize(path, "unknown", now=100)
    assert budget.status(path, "unknown", now=1_000_000)["remaining_usd"] is None
    with pytest.raises(budget.EngineeringSpendRefused):
        budget.reserve("llm:a", ".01", now=1_000_000)
    budget.verify_opening(path, "unknown", opening_cost_usd="39.9",
                          proof_reference="synthetic verified upper bound", now=1_000_000)
    with pytest.raises(budget.EngineeringSpendRefused):
        budget.reserve("llm:b", ".2", now=1_000_001)
    with pytest.raises(budget.EngineeringSpendRefused):
        budget.verify_opening(path, "unknown", opening_cost_usd="0", proof_reference="reset")


def test_missing_mount_is_not_created(tmp_path, monkeypatch):
    path = tmp_path / "missing.sqlite"
    monkeypatch.setenv("ENGINEERING_SPEND_LEDGER", str(path))
    monkeypatch.setenv("ENGINEERING_SPEND_SCOPE", "a")
    with pytest.raises(budget.EngineeringSpendRefused):
        budget.reserve("llm:a", "1")
    assert not path.exists()


def test_ordinary_clinic_scope_is_not_a_hard_budget(monkeypatch):
    monkeypatch.delenv("ENGINEERING_SPEND_LEDGER", raising=False)
    monkeypatch.delenv("ENGINEERING_SPEND_SCOPE", raising=False)
    assert budget.reserve("llm:clinic-job", None) is None
