"""The connection pool must fit inside the database's own ceiling.

THE DEFECT THIS PINS
--------------------
`app/db/database.py` hardcoded `pool_size=20, max_overflow=10` with no
relationship to `max_connections` or to how many processes run. A constant cannot
be correct across a scale change, and it wasn't.

MEASURED on production 2026-07-26. `myrehab-pg` has **max_connections = 50**.
Scaling `myrehab-api` to 2 instances (x2 gunicorn workers = 4 processes) put
demand at 4 x (20 + 10) = **120** against that 50, plus the rate-limit pool. A
10-clinician load test returned **26 x HTTP 500 out of 240 (10.8%)** at steady
state — not a boot transient; a re-run after boot settled was worse than the
first.

It was ALREADY over-committed at one instance (2 x 30 = 60 > 50) and survived
only because SQLAlchemy pools fill lazily under light load. That is the shape of
a latent defect: correct-looking, and waiting for traffic.

The budget is now derived, so raising DB_EXPECTED_INSTANCES SHRINKS the pools to
fit rather than silently exceeding the server.
"""

from __future__ import annotations

import pytest

from app.db.database import compute_pool_budget


def _budget(monkeypatch, **env):
    monkeypatch.delenv("DB_EXPECTED_PROCESSES", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    return compute_pool_budget()


def _fits(b) -> bool:
    return b["worst_case_total"] + b["reserved"] <= b["max_connections"]


@pytest.mark.parametrize("instances", [1, 2, 3, 4])
def test_the_budget_fits_the_server_ceiling_at_realistic_scale(monkeypatch, instances):
    """THE INVARIANT. Scaling out must never overcommit the database.

    This is the assertion the hardcoded constant could not make.
    """
    b = _budget(
        monkeypatch,
        DB_MAX_CONNECTIONS=50,
        DB_RESERVED_CONNECTIONS=8,
        WEB_CONCURRENCY=2,
        RATE_LIMIT_BACKEND="postgres",
        DB_EXPECTED_INSTANCES=instances,
    )
    assert _fits(b), f"{instances} instances would demand {b['worst_case_total']} of 50"


def test_the_old_hardcoded_values_would_not_have_fitted(monkeypatch):
    """Pins WHY this changed, so nobody restores 20/10 as a 'tuning' step."""
    b = _budget(
        monkeypatch,
        DB_MAX_CONNECTIONS=50,
        DB_RESERVED_CONNECTIONS=8,
        WEB_CONCURRENCY=2,
        RATE_LIMIT_BACKEND="postgres",
        DB_EXPECTED_INSTANCES=2,
    )
    old_demand = b["processes"] * (20 + 10)
    assert old_demand == 120
    assert old_demand > b["max_connections"], "the old constant exceeded the ceiling"
    assert b["worst_case_total"] < old_demand


def test_scaling_out_shrinks_the_per_process_pool(monkeypatch):
    """More processes must mean smaller pools, not more total connections."""
    one = _budget(monkeypatch, DB_MAX_CONNECTIONS=50, DB_EXPECTED_INSTANCES=1, WEB_CONCURRENCY=2)
    two = _budget(monkeypatch, DB_MAX_CONNECTIONS=50, DB_EXPECTED_INSTANCES=2, WEB_CONCURRENCY=2)
    assert two["per_process_total"] < one["per_process_total"]
    assert two["processes"] == 2 * one["processes"]


def test_the_rate_limit_pool_is_charged_to_the_same_budget(monkeypatch):
    """Two pools sharing one server must not each assume the whole ceiling.

    RATE_LIMIT_BACKEND=postgres opens a second small pool per process. Ignoring
    it is how the total overshoots while each part looks reasonable.
    """
    without = _budget(
        monkeypatch, DB_MAX_CONNECTIONS=50, DB_EXPECTED_INSTANCES=2, RATE_LIMIT_BACKEND=""
    )
    with_pg = _budget(
        monkeypatch, DB_MAX_CONNECTIONS=50, DB_EXPECTED_INSTANCES=2, RATE_LIMIT_BACKEND="postgres"
    )
    assert with_pg["rate_limit_reserve"] == 2
    assert without["rate_limit_reserve"] == 0
    assert with_pg["per_process_total"] <= without["per_process_total"]


def test_a_bigger_server_allows_bigger_pools(monkeypatch):
    """The budget must track the ceiling, not a guess."""
    small = _budget(monkeypatch, DB_MAX_CONNECTIONS=50, DB_EXPECTED_INSTANCES=2)
    big = _budget(monkeypatch, DB_MAX_CONNECTIONS=200, DB_EXPECTED_INSTANCES=2)
    assert big["pool_size"] > small["pool_size"]
    assert _fits(big)


def test_reserved_connections_are_actually_held_back(monkeypatch):
    """Boot needs connections precisely when the app is busiest.

    `alembic upgrade`, the seed lock and admin/psql sessions all need one during
    a deploy under load. Consuming the whole ceiling starves them.
    """
    b = _budget(
        monkeypatch, DB_MAX_CONNECTIONS=50, DB_RESERVED_CONNECTIONS=8, DB_EXPECTED_INSTANCES=2
    )
    assert b["reserved"] == 8
    assert b["worst_case_total"] <= b["max_connections"] - b["reserved"]


def test_a_pool_never_collapses_to_zero(monkeypatch):
    """An absurd scale setting must still yield a usable pool, not a dead app."""
    b = _budget(monkeypatch, DB_MAX_CONNECTIONS=50, DB_EXPECTED_INSTANCES=50, WEB_CONCURRENCY=4)
    assert b["pool_size"] >= 1
    assert b["max_overflow"] >= 0


def test_garbage_env_values_fall_back_to_safe_defaults(monkeypatch):
    b = _budget(monkeypatch, DB_MAX_CONNECTIONS="not-a-number", DB_EXPECTED_INSTANCES="")
    assert b["max_connections"] == 50
    assert b["processes"] >= 1
    assert _fits(b)


def test_an_impossible_scale_is_DETECTED_rather_than_silently_overcommitted(monkeypatch):
    """Honesty at the edge, which my first draft of this formula got wrong.

    Below a certain pool size the app cannot function, so at extreme scale the
    floor (1 + 1 per process, plus the rate-limit reserve) genuinely cannot fit a
    50-connection server. The requirement is NOT that the maths always succeeds —
    it is that an impossible budget is REPORTED (`fits: False`, plus an error
    log) instead of quietly producing 500s under load, which is exactly how the
    hardcoded 20/10 failed.
    """
    b = _budget(
        monkeypatch,
        DB_MAX_CONNECTIONS=50,
        DB_RESERVED_CONNECTIONS=8,
        WEB_CONCURRENCY=4,
        RATE_LIMIT_BACKEND="postgres",
        DB_EXPECTED_INSTANCES=8,
    )
    assert not _fits(b), "this scale genuinely does not fit; the test exists to prove we know"
    # And the pool still stays usable rather than collapsing to zero.
    assert b["pool_size"] >= 1 and b["max_overflow"] >= 0
    # The remedy is a bigger server, and the numbers say so.
    bigger = _budget(
        monkeypatch,
        DB_MAX_CONNECTIONS=400,
        DB_RESERVED_CONNECTIONS=8,
        WEB_CONCURRENCY=4,
        RATE_LIMIT_BACKEND="postgres",
        DB_EXPECTED_INSTANCES=8,
    )
    assert _fits(bigger), "raising max_connections must resolve it"


def test_fleet_process_override_sizes_for_maximum_overlap(monkeypatch):
    b = _budget(
        monkeypatch,
        DB_MAX_CONNECTIONS=50,
        DB_RESERVED_CONNECTIONS=8,
        DB_EXPECTED_PROCESSES=7,
        DB_EXPECTED_INSTANCES=2,
        WEB_CONCURRENCY=1,
        RATE_LIMIT_BACKEND="postgres",
    )

    assert b["instances"] == 2
    assert b["workers"] == 1
    assert b["processes"] == 7
    assert b["process_source"] == "fleet_override"
    # (50 - 8 - 4 for the scheduler's pool, reserved once) // 7 - 2 for rate limiting.
    assert b["per_process_affordable"] == 3
    assert b["pool_size"] == 2
    assert b["max_overflow"] == 1
    assert b["worst_case_total"] == (3 + 2) * 7 + 4 == 39
    assert b["worst_case_total"] + b["reserved"] <= 50


@pytest.mark.parametrize("invalid", ["0", "-1", "not-a-number"])
def test_invalid_fleet_override_falls_back_to_instances_times_workers(monkeypatch, invalid):
    b = _budget(
        monkeypatch,
        DB_EXPECTED_PROCESSES=invalid,
        DB_EXPECTED_INSTANCES=3,
        WEB_CONCURRENCY=2,
    )

    assert b["processes"] == 6
    assert b["process_source"] == "instances_times_workers"


def test_impossible_fleet_override_reports_that_it_does_not_fit(monkeypatch):
    b = _budget(
        monkeypatch,
        DB_MAX_CONNECTIONS=50,
        DB_RESERVED_CONNECTIONS=8,
        DB_EXPECTED_PROCESSES=100,
        RATE_LIMIT_BACKEND="postgres",
    )

    assert b["pool_size"] >= 1
    assert b["max_overflow"] >= 0
    assert _fits(b) is False


def test_the_rate_limit_storage_pool_is_not_hardcoded():
    """The residual 1.7% of 500s came from exactly this.

    `rate_limit_pg` shipped with `_POOL_SIZE = 5, _MAX_OVERFLOW = 5` — 10
    connections per process — while the budget only reserved 2 for it. At 2
    instances x 2 workers the real demand was 4 x (8 + 10) = 72 against
    max_connections = 50, and the leftover "A database error occurred" responses
    under load were that overshoot.

    Budgeting the application pool while leaving a second pool hardcoded is the
    same defect one level down, so this asserts the derivation exists.
    """
    import inspect

    from app.core import rate_limit_pg

    src = inspect.getsource(rate_limit_pg)
    assert "_POOL_SIZE, _MAX_OVERFLOW = _pool_limits()" in src
    assert "_POOL_SIZE = 5" not in src, "the rate-limit pool must not be a constant again"
    assert "compute_pool_budget" in src, "it must draw from the same budget"


def test_the_two_pools_together_fit_the_ceiling(monkeypatch):
    """The number that actually matters: app pool + rate-limit pool, x processes."""
    from app.core.rate_limit_pg import _pool_limits

    b = _budget(
        monkeypatch,
        DB_MAX_CONNECTIONS=50,
        DB_RESERVED_CONNECTIONS=8,
        WEB_CONCURRENCY=2,
        RATE_LIMIT_BACKEND="postgres",
        DB_EXPECTED_INSTANCES=2,
    )
    rl_size, rl_overflow = _pool_limits()
    total = (b["per_process_total"] + rl_size + rl_overflow) * b["processes"]

    assert total + b["reserved"] <= b["max_connections"], (
        f"app+rate-limit pools demand {total} + {b['reserved']} reserved "
        f"against {b['max_connections']}"
    )


def test_a_bigger_server_does_not_inflate_pools_to_fill_it(monkeypatch):
    """The budget is a CEILING, not a target.

    The first version divided the whole ceiling among processes, so upgrading the
    database inflated the pools to match. Measured live 2026-07-26 after the SKU
    upgrade raised max_connections 50 -> 859: it derived pool_size=140 per
    process, 848 of 859 (98.7%), for an app that had run fine on 20.

    Every open connection costs ~5-10 MB of database RAM. Filling the ceiling
    just moves the failure from "too many connections" to "out of memory" — a
    worse failure, because it takes the database down rather than one request.
    """
    small = _budget(monkeypatch, DB_MAX_CONNECTIONS=50, DB_EXPECTED_INSTANCES=4, WEB_CONCURRENCY=1)
    big = _budget(monkeypatch, DB_MAX_CONNECTIONS=859, DB_EXPECTED_INSTANCES=4, WEB_CONCURRENCY=1)

    # A 17x bigger ceiling must NOT give a 17x bigger pool.
    assert big["pool_size"] <= 20, f"pool inflated to {big['pool_size']} to fill the server"
    assert big["worst_case_total"] < big["max_connections"] // 2, (
        f"{big['worst_case_total']} of {big['max_connections']} leaves no headroom"
    )
    # And a small server still shrinks to fit rather than overcommitting.
    assert small["per_process_total"] < big["per_process_total"]
    assert _fits(small)


def test_the_per_process_need_is_configurable_and_bounds_the_pool(monkeypatch):
    """Pool size should track what a process NEEDS, capped by what fits."""
    b = _budget(
        monkeypatch,
        DB_MAX_CONNECTIONS=859,
        DB_EXPECTED_INSTANCES=2,
        WEB_CONCURRENCY=1,
        DB_POOL_MAX_PER_PROCESS=8,
    )
    assert b["per_process_need"] == 8
    assert b["per_process_total"] <= 8


def test_running_server_limit_overrides_stale_capacity_configuration(monkeypatch):
    """Health must compare the budget with PostgreSQL's running value.

    Production reproduced this exact drift: Azure/app configuration said 859,
    while ``SHOW max_connections`` still returned 50 because the non-dynamic
    server parameter had not been applied by a restart. Four app instances then
    budgeted 88 connections against 50 and returned intermittent HTTP 500s.
    """
    from app.db.database import evaluate_pool_budget_against_server

    configured = _budget(
        monkeypatch,
        DB_MAX_CONNECTIONS=859,
        DB_EXPECTED_INSTANCES=4,
        WEB_CONCURRENCY=1,
        RATE_LIMIT_BACKEND="postgres",
    )

    condition = evaluate_pool_budget_against_server(configured, actual_max_connections=50)

    assert condition["configured_max_connections"] == 859
    assert condition["actual_max_connections"] == 50
    assert condition["configuration_matches_server"] is False
    assert condition["overstates_capacity"] is True
    assert condition["fits"] is False
