"""Rate limiting must state the condition of EVERY limiter, not just one.

THE DEFECT THIS PINS
--------------------
There are two independent rate limiters in this app:

  * `core.rate_limit.limiter` — the slowapi decorator limiter guarding 17
    endpoints, including login (5/min), OTP (3/min — SMS costs money) and AI
    plan generation (10/hour),
  * `core.rate_middleware.RateLimiterManager` — the path-based middleware.

Only the middleware's mode was ever reported. `/health.rate_limiter_mode`
returns `_manager.mode`, which reads as a statement about rate limiting in
general. It never was: the slowapi Limiter was constructed with **no
`storage_uri`**, so it always used the `limits` in-memory default regardless of
`USE_REDIS_RATE_LIMIT`.

Consequence: the day Redis is enabled, `/health` announces `"redis"` while every
auth and OTP limit above stays per-process. A security control weaker than the
system claims is worse than one that is honestly weak — nobody goes looking.

Second, quieter root: in-memory counters are per worker process. With N
instances the real limit is N x the configured one — "5 login attempts per
minute" becomes 5N. This app runs at 1 instance (verified live 2026-07-26:
numberOfWorkers=1, no autoscale rules), which is the ONLY reason per-process
counters are correct today. `enforcement_scope` states that instead of assuming
it, so scaling out cannot silently weaken every limit.
"""

from __future__ import annotations

import importlib

import pytest


@pytest.fixture
def reload_rate_limit(monkeypatch):
    """Re-import the limiter modules under a given environment."""

    def _load(**env):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        import app.core.rate_limit as rl

        importlib.reload(rl)
        return rl

    return _load


def test_storage_defaults_to_in_memory_when_redis_is_not_requested(reload_rate_limit):
    rl = reload_rate_limit(USE_REDIS_RATE_LIMIT="false")
    assert rl.rate_limit_storage_uri() == "memory://"
    assert rl.rate_limit_enforcement_scope() == "per_process"


def test_requesting_redis_without_a_url_does_not_silently_pretend_to_be_shared(
    reload_rate_limit,
):
    """The dangerous middle state: an operator believes limits are shared.

    Falling back to memory is correct — inventing a Redis connection is not —
    but it must report `per_process`, or the operator's belief goes unchallenged.
    """
    rl = reload_rate_limit(USE_REDIS_RATE_LIMIT="true", REDIS_URL="")
    assert rl.rate_limit_storage_uri() == "memory://"
    assert rl.rate_limit_enforcement_scope() == "per_process"


def test_a_configured_redis_makes_enforcement_shared(reload_rate_limit):
    rl = reload_rate_limit(USE_REDIS_RATE_LIMIT="true", REDIS_URL="redis://cache:6379/0")
    assert rl.rate_limit_storage_uri() == "redis://cache:6379/0"
    assert rl.rate_limit_enforcement_scope() == "shared"


def test_the_decorator_limiter_actually_uses_the_shared_storage(reload_rate_limit):
    """THE ROOT. The Limiter previously took no storage_uri at all, so it could
    never have been shared no matter what the configuration said."""
    rl = reload_rate_limit(USE_REDIS_RATE_LIMIT="false")
    import inspect

    src = inspect.getsource(rl)
    assert "storage_uri=rate_limit_storage_uri()" in src, (
        "the slowapi Limiter must derive storage from the shared decision, "
        "or it silently stays in per-process memory"
    )


def test_effective_mode_reports_the_weakest_limiter_never_the_best_looking(monkeypatch):
    """A green reading that hides a degraded component is how this stayed hidden."""
    import app.core.rate_middleware as rm

    monkeypatch.setattr(rm._manager, "_mode", "redis", raising=False)
    # `mode` returns "disabled" whenever rate limiting is off for the env, which
    # it is under pytest — force it on so the split-brain case is reachable.
    monkeypatch.setattr(rm, "_rate_limit_disabled", lambda: False, raising=False)
    # Decorators still per-process.
    monkeypatch.setattr(
        "app.core.rate_limit.rate_limit_storage_uri", lambda: "memory://", raising=False
    )
    monkeypatch.setattr(
        "app.core.rate_limit.rate_limit_enforcement_scope", lambda: "per_process", raising=False
    )

    cond = rm.rate_limiter_condition()

    assert cond["middleware"] == "redis"
    assert cond["decorators"] == "memory"
    assert cond["effective"] == "memory", "effective must be the weakest, not the middleware's"
    assert cond["split_brain"] is True
    assert cond["enforcement_scope"] == "per_process"


def test_no_split_brain_when_both_limiters_agree(monkeypatch):
    import app.core.rate_middleware as rm

    monkeypatch.setattr(rm._manager, "_mode", "redis", raising=False)
    monkeypatch.setattr(rm, "_rate_limit_disabled", lambda: False, raising=False)
    monkeypatch.setattr(
        "app.core.rate_limit.rate_limit_storage_uri", lambda: "redis://c:6379/0", raising=False
    )
    monkeypatch.setattr(
        "app.core.rate_limit.rate_limit_enforcement_scope", lambda: "shared", raising=False
    )

    cond = rm.rate_limiter_condition()

    assert cond["effective"] == "redis"
    assert cond["split_brain"] is False
    assert cond["enforcement_scope"] == "shared"


def _stub_backend(monkeypatch, *, uri: str, scope: str):
    monkeypatch.setattr("app.core.rate_limit.rate_limit_storage_uri", lambda: uri, raising=False)
    monkeypatch.setattr(
        "app.core.rate_limit.rate_limit_enforcement_scope", lambda: scope, raising=False
    )
    if scope == "shared":
        monkeypatch.setattr(
            "limits.storage.storage_from_string",
            lambda _uri, **_options: type(
                "HealthyStore",
                (),
                {"check": lambda self: True, "condition": lambda self: {}},
            )(),
        )


def test_postgres_is_recognised_as_shared_enforcement(reload_rate_limit, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db:5432/app")  # pragma: allowlist secret
    rl = reload_rate_limit()
    assert rl.rate_limit_backend() == "postgres"
    assert rl.rate_limit_enforcement_scope() == "shared"


def test_asking_for_postgres_without_a_dsn_reports_per_process(reload_rate_limit, monkeypatch):
    """The dangerous middle state again: an operator believes limits are shared."""
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("RATE_LIMIT_DATABASE_URL", "")
    rl = reload_rate_limit()
    assert rl.rate_limit_storage_uri() == "memory://"
    assert rl.rate_limit_enforcement_scope() == "per_process"


def test_split_brain_is_symmetric_shared_decorators_memory_middleware(monkeypatch):
    """The mirrored blind spot.

    The first version only caught redis-middleware + memory-decorators. Moving
    the DECORATORS to shared storage while the middleware stayed in memory would
    have read as perfectly healthy — the same defect, reflected.
    """
    import app.core.rate_middleware as rm

    monkeypatch.setattr(rm._manager, "_mode", "memory", raising=False)
    monkeypatch.setattr(rm, "_rate_limit_disabled", lambda: False, raising=False)
    monkeypatch.setattr(rm, "_observed_instances", lambda: 0, raising=False)
    _stub_backend(
        monkeypatch, uri="postgresql://u:p@db/app", scope="shared"
    )  # pragma: allowlist secret

    cond = rm.rate_limiter_condition()

    assert cond["decorators"] == "postgres"
    assert cond["middleware"] == "memory"
    assert cond["split_brain"] is True, "a shared/per-process disagreement must be flagged"
    assert cond["effective"] == "memory", "effective must never be the stronger of the two"


def test_both_on_postgres_is_coherent(monkeypatch):
    import app.core.rate_middleware as rm

    monkeypatch.setattr(rm._manager, "_mode", "postgres", raising=False)
    monkeypatch.setattr(rm, "_rate_limit_disabled", lambda: False, raising=False)
    monkeypatch.setattr(rm, "_observed_instances", lambda: 1, raising=False)
    _stub_backend(
        monkeypatch, uri="postgresql://u:p@db/app", scope="shared"
    )  # pragma: allowlist secret

    cond = rm.rate_limiter_condition()

    assert cond["effective"] == "postgres"
    assert cond["split_brain"] is False
    assert cond["under_enforced"] is False


def test_two_limiters_shared_but_by_different_stores_is_not_reported_as_one(monkeypatch):
    """Redis middleware + Postgres decorators is coherent-ish but not identical.

    Reporting either store's name would overstate the arrangement, so it reads
    as `mixed_shared` rather than silently picking the nicer-looking one.
    """
    import app.core.rate_middleware as rm

    monkeypatch.setattr(rm._manager, "_mode", "redis", raising=False)
    monkeypatch.setattr(rm, "_rate_limit_disabled", lambda: False, raising=False)
    monkeypatch.setattr(rm, "_observed_instances", lambda: 1, raising=False)
    _stub_backend(
        monkeypatch, uri="postgresql://u:p@db/app", scope="shared"
    )  # pragma: allowlist secret

    cond = rm.rate_limiter_condition()

    assert cond["effective"] == "mixed_shared"
    assert cond["split_brain"] is False


def test_multiple_instances_with_per_process_limits_is_flagged(monkeypatch):
    """THE ASSERTION THAT REMOVES THE LANDMINE.

    Per-process counters are correct at exactly ONE instance and silently wrong
    above it: every limit is multiplied by the instance count. Previously
    nothing measured the instance count, so scaling out weakened every limit
    with no signal anywhere. Now it is detected, not remembered.
    """
    import app.core.rate_middleware as rm

    monkeypatch.setattr(rm._manager, "_mode", "memory", raising=False)
    monkeypatch.setattr(rm, "_rate_limit_disabled", lambda: False, raising=False)
    monkeypatch.setattr(rm, "_observed_instances", lambda: 3, raising=False)
    _stub_backend(monkeypatch, uri="memory://", scope="per_process")

    cond = rm.rate_limiter_condition()

    assert cond["observed_instances"] == 3
    assert cond["under_enforced"] is True


def test_one_instance_with_per_process_limits_is_correct_and_quiet(monkeypatch):
    """Today's real state. It must NOT be flagged, or the alarm gets ignored."""
    import app.core.rate_middleware as rm

    monkeypatch.setattr(rm._manager, "_mode", "memory", raising=False)
    monkeypatch.setattr(rm, "_rate_limit_disabled", lambda: False, raising=False)
    monkeypatch.setattr(rm, "_observed_instances", lambda: 1, raising=False)
    _stub_backend(monkeypatch, uri="memory://", scope="per_process")

    cond = rm.rate_limiter_condition()

    assert cond["observed_instances"] == 1
    assert cond["under_enforced"] is False


def test_shared_limits_are_never_flagged_however_many_instances(monkeypatch):
    """Once counters are shared, instance count stops mattering."""
    import app.core.rate_middleware as rm

    monkeypatch.setattr(rm._manager, "_mode", "postgres", raising=False)
    monkeypatch.setattr(rm, "_rate_limit_disabled", lambda: False, raising=False)
    monkeypatch.setattr(rm, "_observed_instances", lambda: 9, raising=False)
    _stub_backend(
        monkeypatch, uri="postgresql://u:p@db/app", scope="shared"
    )  # pragma: allowlist secret

    cond = rm.rate_limiter_condition()

    assert cond["under_enforced"] is False


def test_shared_store_health_check_is_part_of_the_condition(monkeypatch):
    import app.core.rate_middleware as rm

    class UnhealthyStore:
        def check(self):
            return False

        def condition(self):
            return {
                "backend": "postgres",
                "shared": True,
                "degraded": True,
                "last_error": "postgresql://secret@host/database",
            }

    monkeypatch.setattr(rm._manager, "_mode", "postgres", raising=False)
    monkeypatch.setattr(rm, "_rate_limit_disabled", lambda: False, raising=False)
    monkeypatch.setattr(rm, "_observed_instances", lambda: 1, raising=False)
    _stub_backend(
        monkeypatch, uri="postgresql://u:p@db/app", scope="shared"
    )  # pragma: allowlist secret
    monkeypatch.setattr("limits.storage.storage_from_string", lambda _uri: UnhealthyStore())

    cond = rm.rate_limiter_condition()

    assert cond["store"]["healthy"] is False


def test_redis_health_probe_has_a_bounded_socket_timeout(monkeypatch):
    import app.core.rate_middleware as rm

    captured = {}

    class HealthyStore:
        def check(self):
            return True

    def storage_from_string(uri, **options):
        captured.update(uri=uri, **options)
        return HealthyStore()

    monkeypatch.setattr(rm._manager, "_mode", "redis", raising=False)
    monkeypatch.setattr(rm, "_rate_limit_disabled", lambda: False, raising=False)
    monkeypatch.setattr(rm, "_observed_instances", lambda: 1, raising=False)
    _stub_backend(monkeypatch, uri="redis://cache:6379/0", scope="shared")
    monkeypatch.setattr("limits.storage.storage_from_string", storage_from_string)

    condition = rm.rate_limiter_condition()

    assert condition["store"]["healthy"] is True
    assert captured["socket_connect_timeout"] == 1
    assert captured["socket_timeout"] == 1
