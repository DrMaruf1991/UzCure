"""A process that cannot load the signed policy claims nothing (review I1).

The worker loads the policy after its claim, so a missing, mistyped or
not-yet-effective bundle failed every queued and released job as
UNEXPECTED_ERROR, which no retry admits. The dispatcher now checks the policy
once per pass and leaves the queue alone until it loads.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

import app.features.plan_generation.settings as plan_settings
from app.features.plan_generation.jobs import worker


@pytest.fixture(autouse=True)
def _fresh_dispatcher_state(monkeypatch):
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    monkeypatch.setattr(worker, "_POLICY_HOLD", None, raising=False)
    for registry in (worker._DISPATCHED_IDS, worker._INFLIGHT_BY_CLINIC, worker._TASK_BY_JOB):
        registry.clear()
    worker._INFLIGHT_TASKS.clear()
    yield
    for registry in (worker._DISPATCHED_IDS, worker._INFLIGHT_BY_CLINIC, worker._TASK_BY_JOB):
        registry.clear()
    worker._INFLIGHT_TASKS.clear()


@pytest.mark.asyncio
async def test_no_bundle_leaves_the_queue_alone_and_a_bundle_releases_it(monkeypatch, caplog):
    bundle = plan_settings.get_plan_v2_settings().PLAN_V3_POLICY_BUNDLE
    configured = {"bundle": ""}
    monkeypatch.setattr(
        plan_settings,
        "get_plan_v2_settings",
        lambda: SimpleNamespace(
            PLAN_V3_POLICY_BUNDLE=configured["bundle"], PLAN_V3_APPROVED_POLICY_HASH=""
        ),
    )
    started: list[str] = []

    async def poll(fn):
        return [("queued-job", 7)]

    async def claim(*, job_id, payload=None):
        # The worker claims, then pays a provider. Never reached means neither.
        started.append(job_id)
        await asyncio.sleep(10)

    monkeypatch.setattr(worker, "db_in_thread", poll)
    monkeypatch.setattr(worker, "_run_job", claim)
    monkeypatch.setattr(worker, "_IDLE_POLL_SECONDS", 0.01)
    caplog.set_level(logging.ERROR, logger=worker.logger.name)
    task = asyncio.create_task(worker._dispatcher_loop())
    try:
        await asyncio.sleep(0.2)
        assert started == [], "a pass without a loadable policy claimed a queued job"
        held = [r for r in caplog.records if "clinical_policy_unavailable" in r.getMessage()]
        assert len(held) == 1, f"the hold logged {len(held)} times; once per state change"
        assert bundle[:40] not in caplog.text

        configured["bundle"] = bundle
        await asyncio.sleep(0.2)
        assert started == ["queued-job"], "the next pass with a policy did not claim"
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for running in list(worker._INFLIGHT_TASKS):
            running.cancel()


@pytest.mark.parametrize("bundle", ["[]", "null", '"{}"'])
def test_a_bundle_that_is_not_an_object_holds_too(monkeypatch, bundle):
    # JSON that parses to a list, null or a string raised AttributeError, which
    # the hold did not catch: the dispatcher logged a traceback every pass.
    monkeypatch.setattr(
        plan_settings,
        "get_plan_v2_settings",
        lambda: SimpleNamespace(PLAN_V3_POLICY_BUNDLE=bundle, PLAN_V3_APPROVED_POLICY_HASH=""),
    )
    assert worker._policy_allows_claims() is False
