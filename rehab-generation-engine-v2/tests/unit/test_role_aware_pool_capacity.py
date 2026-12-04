"""The deployed 50-slot server reserves 15 slots unavailable to the app role."""

from app.db.database import compute_pool_budget, evaluate_pool_budget_against_server
import os
import pytest
from sqlalchemy import text


def configure(monkeypatch):
    for key, value in {
        "DB_MAX_CONNECTIONS": "50",
        "DB_RESERVED_CONNECTIONS": "8",
        "DB_SERVER_RESERVED_CONNECTIONS": "15",
        "DB_EXPECTED_PROCESSES": "7",
        "DB_EXPECTED_INSTANCES": "2",
        "WEB_CONCURRENCY": "1",
        "RATE_LIMIT_BACKEND": "postgres",
        "DB_RATE_LIMIT_CONNECTIONS": "1",
        "DATABASE_URL": "postgresql://admin@localhost/test",
        "APP_DATABASE_URL": "postgresql://app@localhost/test",
    }.items():
        monkeypatch.setenv(key, value)


def test_all_independent_pools_share_the_server_budget(monkeypatch):
    configure(monkeypatch)
    budget = compute_pool_budget()
    # Before the fix, the admin engine silently copied the full app pool.
    admin_limit = budget.get("admin_pool_total", budget["per_process_total"])
    actual_fleet = (
        budget["per_process_total"] + admin_limit + budget["rate_limit_reserve"]
    ) * budget["processes"]
    # The scheduler's own pool, in the one process that runs it (P2-T18 follow-up).
    actual_fleet += budget["scheduler_connections"]
    assert budget["worst_case_total"] == actual_fleet
    assert actual_fleet + 15 + 8 <= 50


def test_server_reservations_and_operational_headroom_are_separate(monkeypatch):
    configure(monkeypatch)
    budget = compute_pool_budget()
    assert budget["reserved"] == 23
    assert budget["worst_case_total"] <= 27


def test_reserved_slot_drift_cannot_report_a_false_fit():
    deployed = {
        "max_connections": 50,
        "reserved": 8,
        "worst_case_total": 42,
        "per_process_total": 4,
        "rate_limit_reserve": 2,
        "instances": 2,
        "workers": 1,
        "server_reserved_connections": 15,
        "operational_headroom": 8,
    }
    assert evaluate_pool_budget_against_server(deployed, 50)["fits"] is False


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="requires isolated PostgreSQL")
def test_capacity_probe_reads_actual_postgresql_role_privileges():
    from app.db.database import engine, read_server_connection_capacity

    with engine.begin() as connection:
        connection.execute(text("CREATE ROLE uzcure_capacity_test_role NOLOGIN NOSUPERUSER"))
        try:
            ordinary = read_server_connection_capacity(connection, "uzcure_capacity_test_role")
            assert ordinary["runtime_superuser"] is False
            assert ordinary["runtime_reserved_access"] is False
            assert (
                ordinary["inaccessible_reserved_connections"]
                == ordinary["super_reserved"] + ordinary["role_reserved"]
            )
            connection.execute(
                text("GRANT pg_use_reserved_connections TO uzcure_capacity_test_role")
            )
            privileged = read_server_connection_capacity(connection, "uzcure_capacity_test_role")
            assert privileged["runtime_reserved_access"] is True
            assert privileged["inaccessible_reserved_connections"] == privileged["super_reserved"]
        finally:
            connection.execute(text("DROP ROLE uzcure_capacity_test_role"))
