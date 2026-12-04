"""F-11: SCHEDULED_LLM_JOBS_ENABLED=false stops every paid LLM request a scheduled job makes.

Owner decision 2026-10-09: the host's background LLM cron jobs are switched off on staging; production
(the setting unset or true) is unchanged. The gate sits where the paid request is made
(llm_router._ledgered, before the usage ledger reserves a row), and every job the background scheduler
runs carries the marker it reads (MarkedScheduler.add_job). These tests drive the real router, a real
provider class with a client double and the real scheduler wrapper.
"""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import scheduled_llm_gate as gate
from app.services import llm_router
from app.services import llm_usage_ledger


class _Completions:
    def __init__(self):
        self.calls = 0

    async def create(self, **kwargs):
        self.calls += 1
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
            usage=SimpleNamespace(prompt_tokens=3, completion_tokens=2),
        )


class _Provider(llm_router.OpenAIProvider):
    model = "test-model"

    def __init__(self):
        self.completions = _Completions()
        self.client = SimpleNamespace(chat=SimpleNamespace(completions=self.completions))


@pytest.fixture
def world(monkeypatch):
    provider = _Provider()
    router = object.__new__(llm_router.LLMRouter)
    router._providers = [provider]
    router._breakers = {}
    router._total_calls = 0
    router._total_cost = 0.0
    reserved = []

    async def ledger_double(provider_name, model, send, *, usage, price=None, endpoint=None):
        reserved.append((provider_name, model, dict(llm_usage_ledger._ATTRIBUTION.get() or {})))
        return await send()

    monkeypatch.setattr(llm_usage_ledger, "ledger_call", ledger_double)

    class _Settings:  # the router's own settings, with the call's numeric knobs fixed
        LLM_TEMPERATURE = 0.0
        LLM_TIMEOUT_OPENAI = 30.0

        def __getattr__(self, name):
            return getattr(real_settings, name)

    real_settings = llm_router.settings
    monkeypatch.setattr(llm_router, "settings", _Settings())
    return SimpleNamespace(router=router, provider=provider, reserved=reserved)


async def _education_job(router, patients=(1, 2, 3)):
    """Shaped like the real per-patient jobs: a broad except around each patient's call."""
    sent = 0
    for patient_id in patients:
        try:
            await router.generate_subtask("card", system_instruction="Write a card.", patient_id=patient_id)
            sent += 1
        except Exception:  # noqa: BLE001 - the shape of the real jobs
            logging.getLogger("job").exception("patient %s failed", patient_id)
    return sent


def _run_as_scheduled(func, *args, job_id="patient_education_morning"):
    return asyncio.run(gate.mark_scheduled_job(func, job_id=job_id)(*args))


def test_disabled_scheduled_job_sends_nothing_bills_nothing_and_is_skipped(world, monkeypatch, caplog):
    monkeypatch.setenv(gate.SETTING, "false")
    caplog.set_level(logging.INFO)

    result = _run_as_scheduled(_education_job, world.router)

    assert result is gate.SKIPPED
    assert world.provider.completions.calls == 0, "the provider double was invoked"
    assert world.reserved == [], "a usage-ledger row was reserved"
    # One skip line, not one error per patient.
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
    skips = [r.getMessage() for r in caplog.records if "job SKIPPED" in r.getMessage()]
    assert len(skips) == 1 and "patient_education_morning" in skips[0], skips


@pytest.mark.parametrize("value", [None, "", "true", "1", "TRUE", "on"])
def test_enabled_scheduled_job_calls_through(world, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(gate.SETTING, raising=False)
    else:
        monkeypatch.setenv(gate.SETTING, value)

    result = _run_as_scheduled(_education_job, world.router)

    assert result == 3
    assert world.provider.completions.calls == 3
    assert [r[2].get("endpoint") for r in world.reserved] == ["subtask"] * 3


@pytest.mark.parametrize("value", ["false", "true", None])
def test_a_request_path_call_is_never_gated(world, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(gate.SETTING, raising=False)
    else:
        monkeypatch.setenv(gate.SETTING, value)

    response = asyncio.run(world.router.generate_subtask("x", system_instruction="Answer the doctor."))

    assert response.text == "ok"
    assert world.provider.completions.calls == 1
    assert len(world.reserved) == 1


def test_an_unreadable_setting_closes_the_gate(world, monkeypatch):
    monkeypatch.setenv(gate.SETTING, "maybe")
    assert gate.scheduled_llm_jobs_enabled() is False
    assert _run_as_scheduled(_education_job, world.router) is gate.SKIPPED
    assert world.provider.completions.calls == 0


def test_a_plain_def_job_is_marked_in_its_thread_and_the_thread_is_left_clean(world, monkeypatch):
    monkeypatch.setenv(gate.SETTING, "false")

    def sync_job():
        return asyncio.run(_education_job(world.router))

    assert gate.mark_scheduled_job(sync_job, job_id="sync")() is gate.SKIPPED
    assert gate.current_scheduled_job() is None
    assert world.provider.completions.calls == 0


def test_a_non_llm_job_keeps_running(monkeypatch):
    monkeypatch.setenv(gate.SETTING, "false")

    async def retention_job():
        assert gate.current_scheduled_job() == "retention"
        return "pruned"

    assert _run_as_scheduled(retention_job, job_id="retention") == "pruned"


def test_the_skipped_run_is_recorded_as_skipped(monkeypatch):
    from apscheduler.events import EVENT_JOB_EXECUTED, JobExecutionEvent

    from app.services import background_scheduler as bs

    recorded = []
    monkeypatch.setattr(bs, "_record_job_run_off_the_loop", lambda *a: recorded.append(a))
    event = JobExecutionEvent(EVENT_JOB_EXECUTED, "board_prep", "default", None, retval=gate.SKIPPED)
    bs._on_job_event(event)
    assert recorded and recorded[0][0] == "skipped"
    recorded.clear()
    bs._on_job_event(JobExecutionEvent(EVENT_JOB_EXECUTED, "board_prep", "default", None, retval=None))
    assert recorded[0][0] == "executed"


def test_every_scheduler_job_carries_the_marker(monkeypatch):
    """Guard: start_scheduler's every job (and any job added later) runs under the marker."""
    from app.core.config import settings
    from app.services import background_scheduler as bs

    assert isinstance(bs.scheduler, bs.MarkedScheduler)
    sched = bs.MarkedScheduler()
    monkeypatch.setattr(bs, "scheduler", sched)
    monkeypatch.setattr(bs, "_take_leader_lock", lambda: object())
    monkeypatch.setattr(settings, "SCHEDULER_ENABLED", True)

    async def started_jobs():
        bs.start_scheduler()  # really started: pending jobs go through the scheduler's store
        try:
            assert sched.running
            # A job added later, while running, is marked the same way.
            sched.add_job(_education_job, "date", run_date="2099-01-01", args=[None], id="added_later")
            return sched.get_jobs()
        finally:
            sched.shutdown(wait=False)

    jobs = asyncio.run(started_jobs())
    assert "added_later" in {j.id for j in jobs}
    assert len(jobs) > 20, len(jobs)
    unmarked = [j.id for j in jobs if getattr(j.func, "__scheduled_llm_gate__", None) != j.id]
    assert unmarked == [], unmarked
    for job in jobs:  # sync stays sync, async stays async
        inner = job.func.__wrapped__
        assert asyncio.iscoroutinefunction(job.func) == asyncio.iscoroutinefunction(inner), job.id

    # No module of the application builds another scheduler that would bypass the marker.
    app_dir = Path(bs.__file__).resolve().parents[1]
    builders = re.compile(r"\b(?:AsyncIOScheduler|BackgroundScheduler|BlockingScheduler)\s*\(")
    elsewhere = [p.relative_to(app_dir.parent).as_posix() for p in app_dir.rglob("*.py")
                 if builders.search(p.read_text(encoding="utf-8")) and p != Path(bs.__file__).resolve()]
    assert elsewhere == [], elsewhere
    assert builders.findall(Path(bs.__file__).read_text(encoding="utf-8")) == [], \
        "background_scheduler builds a bare scheduler"
