"""HX F-G14 (worker side): one generation loads the signed policy and verifies its snapshot once.

Measured at 879cf4c on one job: the durable Patient360 snapshot's owner, fingerprint and source
mapping were verified seven times (`snapshot_sources`, called by the case text, the source ids, the
source texts and the documents-not-attached builders, twice inside each) on one unchanged snapshot,
and the signed policy bundle was parsed and hash-verified by the dispatcher pass that claimed the job
and again by the job itself moments later in the same process. Both are now done once and passed down.

The enqueue route's own policy read is a different input: it runs in the request that admits the job,
possibly in another process and long before a claim; the configured bundle can change in between (a
deploy, an effective date passing), and the claim reads the bundle as it is then. Shown below.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure import configured_policy, patient_context_snapshot
from app.features.plan_generation.jobs import worker
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    real_db,
    seed_job,
)


class _Stop(Exception):
    pass


def _count(monkeypatch, module, name) -> list:
    calls: list = []
    real = getattr(module, name)

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, counted)
    return calls


async def _run_until_the_pipeline(monkeypatch, real_db, job_id: str) -> dict:
    from app.features.plan_generation.application import candidate_runner

    seen: dict = {}

    async def pipeline(**kwargs):
        seen.update(kwargs)
        raise _Stop()

    monkeypatch.setattr(candidate_runner, "run_candidate_generation", pipeline)
    monkeypatch.setattr(worker, "build_llm_provider", lambda: object())
    seed_job(real_db.factory, job_id)
    await worker._run_job(job_id=job_id, payload=dict(PAYLOAD))
    assert seen, "the worker never reached the pipeline"
    return seen


async def test_the_snapshot_is_verified_once_per_generation(real_db, monkeypatch):
    monkeypatch.setattr(
        worker, "_candidate_policy", lambda: SimpleNamespace(policy_hash=lambda: "0" * 64)
    )
    verified = _count(monkeypatch, patient_context_snapshot, "snapshot_sources")
    seen = await _run_until_the_pipeline(monkeypatch, real_db, "snapshot-once")
    assert len(verified) == 1, f"the snapshot was verified {len(verified)} times"
    # What the pipeline received is what the four builders produce.
    assert seen["source_ids"] == list(seen["source_texts"])
    assert seen["case_text"].startswith(PAYLOAD["case_history_text"])
    assert seen["documents_not_attached"] == ()


async def test_the_job_runs_under_the_bundle_its_dispatcher_pass_loaded(real_db, monkeypatch):
    bundle = configured_policy.load_configured_policy()
    loads = _count(monkeypatch, configured_policy, "load_configured_policy")
    worker._POLICY_BY_JOB["policy-once"] = bundle  # what the claiming pass hands the job
    try:
        seen = await _run_until_the_pipeline(monkeypatch, real_db, "policy-once")
    finally:
        worker._POLICY_BY_JOB.pop("policy-once", None)
    assert seen["policy"] is bundle
    assert loads == [], f"the job loaded the policy {len(loads)} more time(s)"


async def test_a_job_started_without_a_pass_loads_its_own(real_db, monkeypatch):
    loads = _count(monkeypatch, configured_policy, "load_configured_policy")
    seen = await _run_until_the_pipeline(monkeypatch, real_db, "policy-own")
    assert len(loads) == 1
    assert seen["policy"].policy_hash() == configured_policy.load_configured_policy().policy_hash()


@pytest.fixture
def _fresh_dispatcher_state(monkeypatch):
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    monkeypatch.setattr(worker, "_POLICY_HOLD", None, raising=False)
    for registry in (worker._DISPATCHED_IDS, worker._INFLIGHT_BY_CLINIC, worker._TASK_BY_JOB, worker._POLICY_BY_JOB):
        registry.clear()
    worker._INFLIGHT_TASKS.clear()
    yield
    for registry in (worker._DISPATCHED_IDS, worker._INFLIGHT_BY_CLINIC, worker._TASK_BY_JOB, worker._POLICY_BY_JOB):
        registry.clear()
    worker._INFLIGHT_TASKS.clear()


async def test_one_dispatcher_pass_loads_the_policy_once_for_the_job_it_starts(
    monkeypatch, _fresh_dispatcher_state
):
    loads = _count(monkeypatch, configured_policy, "load_configured_policy")
    handed: dict = {}
    polls = iter([[("pass-job", 7)]])

    async def poll(fn):
        return next(polls, [])

    async def run_job(*, job_id, payload=None):
        handed[job_id] = worker._POLICY_BY_JOB.get(job_id)

    monkeypatch.setattr(worker, "db_in_thread", poll)
    monkeypatch.setattr(worker, "_run_job", run_job)
    monkeypatch.setattr(worker, "_IDLE_POLL_SECONDS", 0.01)
    task = asyncio.create_task(worker._dispatcher_loop())
    try:
        for _ in range(100):
            await asyncio.sleep(0.01)
            if "pass-job" in handed:
                break
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert handed.get("pass-job") is not None, "the pass handed the job no policy"
    assert len(loads) == 1, f"{len(loads)} loads for one pass and one job"
    assert "pass-job" not in worker._POLICY_BY_JOB, "the handed policy outlived its job"


def test_admission_and_claim_read_the_bundle_at_their_own_time(monkeypatch):
    """Not a repeat: the configured bundle the claim reads can differ from the admitted one."""
    import app.features.plan_generation.settings as plan_settings

    payload = json.loads(plan_settings.get_plan_v2_settings().PLAN_V3_POLICY_BUNDLE)
    configured = {"bundle": json.dumps(payload)}
    monkeypatch.setattr(
        plan_settings,
        "get_plan_v2_settings",
        lambda: SimpleNamespace(
            PLAN_V3_POLICY_BUNDLE=configured["bundle"], PLAN_V3_APPROVED_POLICY_HASH=""
        ),
    )
    admitted = configured_policy.admitted_policy_identity()
    # A deploy between enqueue and claim configures the next bundle revision.
    configured["bundle"] = json.dumps({**payload, "policy_version": payload["policy_version"] + "-next"})
    claimed = worker._claim_policy()
    assert claimed is not None
    assert claimed.policy_version != admitted["policy_version"]
    assert claimed.policy_hash() != admitted["policy_hash"]
