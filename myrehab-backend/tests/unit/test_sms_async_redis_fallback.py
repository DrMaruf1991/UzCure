"""Redis is an optional fast-path for the SMS queue; its absence must be quiet.

Production runs without Redis (REDIS_URL keeps its `redis:6379` default on App
Service), so every send used to emit a warning. That noise made a real incident
harder to read. The fallback itself must still work: dispatch returns False and
the job stays queued in the DB for the worker to poll.
"""

import logging

import pytest

from app.services import sms_async


class _DeadRedis:
    """Stands in for redis.from_url when nothing is listening."""

    def __init__(self, *a, **k):
        pass

    def ping(self):
        raise OSError("Error -2 connecting to redis:6379. Name or service not known.")

    def lpush(self, *a, **k):
        raise OSError("Error -2 connecting to redis:6379. Name or service not known.")


@pytest.fixture(autouse=True)
def _reset_module_state(monkeypatch):
    # This file is about a CONFIGURED Redis that is reachable, unreachable, or
    # flaky -- distinct from "not configured at all" (P2-T11 fix round 1),
    # which now short-circuits before any of this dial/cooldown/cache logic.
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    sms_async._redis_client = None
    sms_async._redis_retry_after = 0.0
    sms_async._redis_fallback_logged = False
    yield
    sms_async._redis_client = None
    sms_async._redis_retry_after = 0.0
    sms_async._redis_fallback_logged = False


def _install_dead_redis(monkeypatch):
    fake_mod = type("m", (), {"from_url": staticmethod(lambda *a, **k: _DeadRedis())})
    monkeypatch.setattr(sms_async, "redis", fake_mod)


def test_not_configured_means_no_dial_at_all(monkeypatch):
    """P2-T11 fix round 1: unconfigured (no REDIS_URL) must never even try to
    dial, unlike an unreachable-but-configured Redis, which is dialled and
    then fails."""
    monkeypatch.delenv("REDIS_URL", raising=False)
    dialled: list[bool] = []
    monkeypatch.setattr(
        sms_async,
        "redis",
        type("m", (), {"from_url": staticmethod(lambda *a, **k: dialled.append(True))}),
    )

    assert sms_async._get_redis_client() is None
    assert dialled == [], "must never dial when REDIS_URL is unset"


def test_unreachable_redis_yields_no_client(monkeypatch):
    _install_dead_redis(monkeypatch)
    # from_url is lazy, so without an explicit ping this would return a client
    # that looks healthy and only fails later on lpush.
    assert sms_async._get_redis_client() is None


def test_dispatch_returns_false_so_job_stays_queued(monkeypatch):
    _install_dead_redis(monkeypatch)
    assert sms_async.dispatch_sms_job(123) is False


def test_redis_unavailable_warns_once_not_per_send(monkeypatch, caplog):
    _install_dead_redis(monkeypatch)

    with caplog.at_level(logging.WARNING, logger=sms_async.logger.name):
        for job_id in range(10):
            sms_async.dispatch_sms_job(job_id)

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1, f"expected a single warning, got {len(warnings)}"
    assert "DB polling" in warnings[0].getMessage()


def test_cooldown_prevents_reprobing_on_every_call(monkeypatch):
    probes = {"n": 0}

    def counting_from_url(*a, **k):
        probes["n"] += 1
        return _DeadRedis()

    monkeypatch.setattr(
        sms_async, "redis", type("m", (), {"from_url": staticmethod(counting_from_url)})
    )

    for job_id in range(10):
        sms_async.dispatch_sms_job(job_id)

    assert probes["n"] == 1, "should probe once, then stay on the cooldown"


def test_healthy_redis_is_cached_and_used(monkeypatch):
    pushed: list = []

    class _LiveRedis:
        def ping(self):
            return True

        def lpush(self, key, payload):
            pushed.append((key, payload))
            return 1

    monkeypatch.setattr(
        sms_async, "redis", type("m", (), {"from_url": staticmethod(lambda *a, **k: _LiveRedis())})
    )

    assert sms_async.dispatch_sms_job(7) is True
    assert len(pushed) == 1
    assert pushed[0][0] == sms_async.SMS_QUEUE_KEY
