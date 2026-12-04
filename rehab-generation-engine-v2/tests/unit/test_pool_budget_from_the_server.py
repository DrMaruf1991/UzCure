"""Pools, and the in-flight ceiling derived from them, are sized from the
reserve the server really holds (A-DB-2), not from a hand-set number that
production never set."""

from __future__ import annotations

import pytest

from app.db.database import compute_pool_budget, evaluate_pool_budget_against_server

# What read_server_connection_capacity reads on myrehab-pg: 50 slots, 15 of
# them out of the runtime role's reach (memory pg-connection-ceiling: 35 usable
# of 50). The 3 + 12 split is illustrative; the total is production's.
_SERVER = {
    "maximum": 50,
    "super_reserved": 3,
    "role_reserved": 12,
    "runtime_superuser": False,
    "runtime_reserved_access": False,
}


class _Server:
    def execute(self, statement, params):
        return self

    def mappings(self):
        return self

    def one(self):
        return dict(_SERVER)


@pytest.fixture
def api_fleet(monkeypatch):
    # The production api shape (prod-facts.md:13), with the pool left to the
    # code's own per-process need instead of the hand-set cap of 3.
    for key, value in {
        "DB_MAX_CONNECTIONS": "50",
        "DB_RESERVED_CONNECTIONS": "8",
        "DB_EXPECTED_PROCESSES": "4",
        "DB_EXPECTED_INSTANCES": "2",
        "WEB_CONCURRENCY": "1",
        "RATE_LIMIT_BACKEND": "postgres",
        "DB_RATE_LIMIT_CONNECTIONS": "2",
        "DB_ADMIN_POOL_CONNECTIONS": "1",
        "DATABASE_URL": "postgresql://admin@localhost/test",
        "APP_DATABASE_URL": "postgresql://app@localhost/test",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("DB_SERVER_RESERVED_CONNECTIONS", raising=False)
    monkeypatch.delenv("DB_POOL_MAX_PER_PROCESS", raising=False)
    return monkeypatch


def test_the_start_scripts_read_the_reserve_the_server_really_holds():
    from app.db.server_budget import server_budget_inputs

    assert server_budget_inputs(_Server(), "myrehab_app") == {
        "DB_MAX_CONNECTIONS": 50,
        "DB_SERVER_RESERVED_CONNECTIONS": 15,
    }


def test_a_pool_sized_without_the_reserve_does_not_fit_the_server_it_runs_on(api_fleet):
    from app.db.database import read_server_connection_capacity

    capacity = read_server_connection_capacity(_Server(), "myrehab_app")
    assert (
        evaluate_pool_budget_against_server(compute_pool_budget(), 50, server_capacity=capacity)[
            "fits"
        ]
        is False
    )


def test_a_pool_sized_from_the_real_reserve_fits(api_fleet):
    from app.db.database import read_server_connection_capacity
    from app.db.server_budget import server_budget_inputs

    for key, value in server_budget_inputs(_Server(), "myrehab_app").items():
        api_fleet.setenv(key, str(value))
    budget = compute_pool_budget()
    capacity = read_server_connection_capacity(_Server(), "myrehab_app")
    verdict = evaluate_pool_budget_against_server(budget, 50, server_capacity=capacity)
    assert budget["reserved"] == verdict["effective_reserved_connections"] == 23
    assert verdict["fits"] is True


def test_the_in_flight_ceiling_follows_the_real_reserve(api_fleet):
    from app.db.server_budget import server_budget_inputs
    from app.features.plan_generation.jobs import worker

    unrefined = worker._max_inflight()
    for key, value in server_budget_inputs(_Server(), "myrehab_app").items():
        api_fleet.setenv(key, str(value))
    refined = worker._max_inflight()
    # 1, not 2: the scheduler's pool (4) is reserved once before the division,
    # and (50 - 23 - 4) // 4 leaves each process 2 (P2-T18 follow-up).
    assert refined == compute_pool_budget()["per_process_total"] - 1 == 1
    assert unrefined > refined, "sized as if all 50 slots were usable"


# The P2-T18 review's table: at 50 connections, 8 of headroom and 4 processes,
# server truth (15 out of reach), PostgreSQL rate limiting and a separate admin
# URL give per-process totals of 3, 5, 7 or 10. The scheduler ran its 2 hop
# connections and the leader lock out of the leader's share, which left the
# leader nothing for requests at 3. Its pool (the 2 threads, the leader lock
# and the audit chainer's lock) is now reserved once per fleet.
_REVIEW_TABLE = {
    # per-process total before: (inputs, per-process total now)
    3: ({"DB_SERVER_RESERVED_CONNECTIONS": "15"}, 2),
    5: ({"DB_SERVER_RESERVED_CONNECTIONS": "15", "RATE_LIMIT_BACKEND": ""}, 4),
    7: ({}, 6),
    10: ({"RATE_LIMIT_BACKEND": "", "APP_DATABASE_URL": ""}, 9),
}


@pytest.mark.parametrize("before", sorted(_REVIEW_TABLE), ids=lambda t: f"was-{t}")
def test_the_fleet_fits_with_the_scheduler_share_reserved_once(api_fleet, before):
    inputs, now = _REVIEW_TABLE[before]
    for key, value in inputs.items():
        api_fleet.setenv(key, value)
    budget = compute_pool_budget()
    share = budget["scheduler_connections"]
    per_process = (
        budget["per_process_total"] + budget["rate_limit_reserve"] + budget["admin_pool_total"]
    )

    assert share == 4, "two scheduler threads, the leader lock and the chainer's lock"
    assert budget["per_process_total"] == now
    assert budget["worst_case_total"] == per_process * budget["processes"] + share
    assert budget["worst_case_total"] <= budget["max_connections"] - budget["reserved"]
    # An unannounced extra instance adds its workers, not another scheduler.
    extra = budget["instances"] + 1
    verdict = evaluate_pool_budget_against_server(budget, 50, observed_instances=extra)
    assert verdict["worst_case_at_observed_scale"] == (
        per_process * (budget["processes"] + budget["workers"]) + share
    )


def test_the_scheduler_share_is_configurable(api_fleet):
    api_fleet.setenv("DB_SCHEDULER_CONNECTIONS", "5")
    assert compute_pool_budget()["scheduler_connections"] == 5


@pytest.mark.parametrize("override", ["1", "3"])
def test_an_override_below_the_pool_cannot_lower_the_share(api_fleet, caplog, override):
    """Review Important 1. The leader opens SCHEDULER_POOL_SIZE connections
    whatever DB_SCHEDULER_CONNECTIONS says, so a smaller share would make the
    budget and /health understate real demand."""
    from app.db.database import SCHEDULER_POOL_SIZE

    default = compute_pool_budget()
    api_fleet.setenv("DB_SCHEDULER_CONNECTIONS", override)
    with caplog.at_level("WARNING"):
        clamped = compute_pool_budget()

    assert clamped["scheduler_connections"] == default["scheduler_connections"]
    assert clamped["scheduler_connections"] == SCHEDULER_POOL_SIZE
    assert clamped["worst_case_total"] == default["worst_case_total"]
    assert "DB_SCHEDULER_CONNECTIONS" in caplog.text
