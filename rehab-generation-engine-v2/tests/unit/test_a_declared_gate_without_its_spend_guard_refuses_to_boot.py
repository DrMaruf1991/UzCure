"""A process whose every paid request would be refused does not start.

Staging, 2026-10-09: REAL_API_GATE=on and no ENGINEERING_SPEND_* (docker exec env,
key names only). With the shared engineering spend guard (06d1d08) every
generation call raised EngineeringSpendRefused - a GenerationSpendCapReached a
doctor reads as "budget exhausted" - while boot and /health stayed green.
`real_api_gate.boot_refusal` names the contradiction and start.sh refuses to
start on it, as it refuses a stop budget shorter than the drain.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from app.features.plan_generation.infrastructure import engineering_spend_budget as budget
from app.features.plan_generation.infrastructure.real_api_gate import boot_refusal


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in ("REAL_API_GATE", "ENGINEERING_SPEND_LEDGER", "ENGINEERING_SPEND_SCOPE"):
        monkeypatch.delenv(name, raising=False)


def _guard(monkeypatch, tmp_path, *, opening):
    path = str(tmp_path / "engineering.sqlite")
    budget.initialize(path, "staging-engineering", opening_cost_usd=opening,
                      proof_reference="staging call ledger, last 24h" if opening is not None else "")
    monkeypatch.setenv("ENGINEERING_SPEND_LEDGER", path)
    monkeypatch.setenv("ENGINEERING_SPEND_SCOPE", "staging-engineering")


def test_no_declared_gate_needs_no_guard():
    assert boot_refusal() is None


def test_a_declared_gate_without_the_guard_refuses(monkeypatch):
    monkeypatch.setenv("REAL_API_GATE", "on")
    assert "ENGINEERING_SPEND_LEDGER" in boot_refusal()


def test_a_guard_whose_ledger_is_missing_refuses(monkeypatch, tmp_path):
    monkeypatch.setenv("REAL_API_GATE", "on")
    monkeypatch.setenv("ENGINEERING_SPEND_LEDGER", str(tmp_path / "absent.sqlite"))
    monkeypatch.setenv("ENGINEERING_SPEND_SCOPE", "staging-engineering")
    assert "unusable" in boot_refusal()
    assert not (tmp_path / "absent.sqlite").exists(), "a boot check must never create an allowance"


def test_a_guard_with_no_verified_opening_refuses(monkeypatch, tmp_path):
    monkeypatch.setenv("REAL_API_GATE", "on")
    _guard(monkeypatch, tmp_path, opening=None)
    assert "verified opening" in boot_refusal()


def test_a_verified_guard_boots(monkeypatch, tmp_path):
    monkeypatch.setenv("REAL_API_GATE", "on")
    _guard(monkeypatch, tmp_path, opening="5")
    assert boot_refusal() is None


def test_the_module_exits_nonzero_with_a_fatal_line(monkeypatch):
    monkeypatch.setenv("REAL_API_GATE", "on")
    run = subprocess.run([sys.executable, "-m", "app.features.plan_generation.infrastructure.real_api_gate"],
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 1 and run.stderr.startswith("FATAL:")
