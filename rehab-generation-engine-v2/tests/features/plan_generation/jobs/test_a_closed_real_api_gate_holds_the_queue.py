"""NEVER-FAIL e8 (owner 2026-10-04): a closed paid-request gate holds the queue.

REAL_API_GATE refuses every real provider request outside a deployed
ENVIRONMENT unless the run is declared (owner's zero-waste rule). It was met
only after the claim, at the first provider call, where the pipeline delivered
an empty GENERATION_DRAFT_SERVICE_FAULT draft: the doctor's generation thrown
away for configuration an operator corrects (an unset or mistyped ENVIRONMENT
on a host, an undeclared local run). The dispatcher now asks the gate before it
claims, as it asks for the signed policy (e11): the queue waits untouched, the
operator is alerted once per change, and the same pass that finds the gate open
claims the job. A process on local fixtures sends nothing and is never held.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure import real_api_gate
from app.features.plan_generation.jobs import worker

GATE_VARS = (
    "REAL_API_GATE", "REAL_API_PURPOSE", "REAL_API_RUN_ID", "REAL_API_EXPECTED", "REAL_API_WHY_NOT_OFFLINE",
)


@pytest.fixture(autouse=True)
def _fresh_dispatcher_state(monkeypatch):
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    monkeypatch.setattr(worker, "_POLICY_HOLD", None, raising=False)
    monkeypatch.setattr(worker, "_GATE_HOLD", None, raising=False)
    for registry in (worker._DISPATCHED_IDS, worker._INFLIGHT_BY_CLINIC, worker._TASK_BY_JOB):
        registry.clear()
    worker._INFLIGHT_TASKS.clear()
    yield
    for registry in (worker._DISPATCHED_IDS, worker._INFLIGHT_BY_CLINIC, worker._TASK_BY_JOB):
        registry.clear()
    worker._INFLIGHT_TASKS.clear()


def _outside_tests(monkeypatch, environment: str, *, fixture_mode: bool = False) -> None:
    """The gate as a real process sees it (inside pytest it defers to the socket guard)."""
    from app.core import config

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    for name in GATE_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ENVIRONMENT", environment)
    # S1/ENV-1: the gate opens for the declared class only; the label is inert.
    monkeypatch.setenv(
        "DEPLOYMENT_CLASS", environment if environment in ("staging", "production") else "local"
    )
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(LLM_FIXTURE_MODE=fixture_mode))


def _alerts(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "code=REAL_API_GATE_CLOSED" in r.getMessage()]


@pytest.mark.parametrize("environment", ["", "prod", "development"])
def test_a_closed_gate_holds_claims_and_alerts_once(monkeypatch, caplog, environment):
    _outside_tests(monkeypatch, environment)
    caplog.set_level(logging.ERROR)
    assert worker._real_api_gate_allows_claims() is False
    assert worker._real_api_gate_allows_claims() is False
    alerts = _alerts(caplog)
    assert len(alerts) == 1 and "reason=gate_off" in alerts[0], alerts
    assert environment == "" or environment not in alerts[0].split("reason=")[0]


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_a_deployed_environment_opens_the_claims(monkeypatch, environment):
    _outside_tests(monkeypatch, environment)
    assert worker._real_api_gate_allows_claims() is True


def test_a_local_fixture_run_is_never_held(monkeypatch):
    _outside_tests(monkeypatch, "development", fixture_mode=True)
    assert worker._real_api_gate_allows_claims() is True


@pytest.mark.asyncio
async def test_the_queue_waits_while_the_gate_is_closed_and_runs_when_it_opens(monkeypatch, caplog):
    state = {"open": False}

    def gate(provider, stage=None):
        if not state["open"]:
            raise real_api_gate.RealApiGateClosed("closed", reason="gate_off")

    monkeypatch.setattr(real_api_gate, "check", gate)
    monkeypatch.setattr(worker, "_policy_allows_claims", lambda: True)
    started: list[str] = []

    async def poll(fn):
        return [("queued-job", 7)]

    async def claim(*, job_id, payload=None):
        started.append(job_id)  # the worker claims, then pays a provider
        await asyncio.sleep(10)

    monkeypatch.setattr(worker, "db_in_thread", poll)
    monkeypatch.setattr(worker, "_run_job", claim)
    monkeypatch.setattr(worker, "_IDLE_POLL_SECONDS", 0.01)
    caplog.set_level(logging.ERROR)
    task = asyncio.create_task(worker._dispatcher_loop())
    try:
        await asyncio.sleep(0.2)
        assert started == [], "a pass with the gate closed claimed a queued job"
        assert len(_alerts(caplog)) == 1, "alerted once per change, not every pass"
        state["open"] = True
        await asyncio.sleep(0.2)
        assert started == ["queued-job"], "the next pass with the gate open did not claim"
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for running in list(worker._INFLIGHT_TASKS):
            running.cancel()
